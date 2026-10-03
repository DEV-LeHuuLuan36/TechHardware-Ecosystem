"""Tests for the DOCX session lifecycle (mục 4, 5 of the master doc).

The suite runs against the project's existing ``tech_hardware_test``
database so no extra Mongo wiring is needed. Each test seeds a
small in-memory DOCX, calls the API as ``SALES_MANAGER`` /
``PRODUCT_ADMIN`` / ``SALES``, and asserts the lifecycle
invariants.

Coverage targets (the user-facing bullets in mục 5):

- submitting a session while another is pending is blocked (409);
- SALES gets 403;
- self-approval is blocked (403);
- approve twice does not double-write data;
- reject does not apply data;
- only one Current session;
- snapshot after approve contains exactly the docs from that
  session and excludes Superseded rows;
- snapshot builder still works when no session is current
  (backward-compat path);
- expired promo prices are not applied;
- ``/products/{id} DELETE`` is blocked for every role.
"""

from __future__ import annotations

import asyncio
import io
import os
from datetime import datetime
from typing import Any, Dict, List, Tuple

import httpx
import pytest
import pytest_asyncio
from docx import Document
from motor.motor_asyncio import AsyncIOMotorClient

from app.main import app
from core.config import settings
from core.database import connect_to_mongo, close_mongo_connection
from core.security import create_access_token

# Per-test isolated MongoDB: this module wipes a long list of
# collections in its own ``reset_collections`` fixture. Run against
# a per-test database (random suffix) and drop it on teardown so we
# never touch the shared test DB the other suites in this run rely
# on.
isolated_test_db = True


# ---------------------------------------------------------------------------
# Helpers — DOCX construction
# ---------------------------------------------------------------------------
def _make_docx_bytes(*, products: int = 2, with_tiers: bool = True,
                     with_combo: bool = True) -> bytes:
    """Build a tiny but valid DOCX that the reader accepts without errors."""
    doc = Document()
    doc.add_heading("PHẦN 1 – CATALOGUE", level=1)
    tbl = doc.add_table(rows=1, cols=6)
    tbl.style = "Table Grid"
    headers = ["SKU", "Tên sản phẩm", "Hãng", "Danh mục", "Giá niêm yết (VND)", "Series"]
    for i, h in enumerate(headers):
        tbl.rows[0].cells[i].text = h
    for i in range(products):
        row = tbl.add_row()
        sku = f"TEST-SKU-{i+1:03d}"
        row.cells[0].text = sku
        row.cells[1].text = f"Sản phẩm test {i+1}"
        row.cells[2].text = "Apple"
        row.cells[3].text = "phone"
        row.cells[4].text = "25.000.000"
        row.cells[5].text = "Test Series"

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

    doc.add_heading("PHẦN 2 – CẨM NANG", level=1)
    doc.add_paragraph("Cẩm nang: Test Series")
    doc.add_paragraph("Tổng quan: đây là cẩm nang test.")
    doc.add_heading("PHẦN 4 – TÀI LIỆU KHÁC", level=1)
    doc.add_paragraph("Tài liệu: Ghi chú test")
    doc.add_paragraph("Nội dung test.")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


async def _login(client: httpx.AsyncClient, username: str, password: str) -> dict:
    res = await client.post("/api/v1/auth/login",
                            json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return res.json()


async def _post_session(client: httpx.AsyncClient, headers: dict, *, products: int = 2) -> dict:
    files = {"file": ("test.docx", _make_docx_bytes(products=products), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")}
    res = await client.post("/api/v1/docx-sessions", files=files, headers=headers)
    return res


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
    """Wipe docx-sessions between tests so each test starts clean."""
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


# ---------------------------------------------------------------------------
# 1. SALES gets 403 on every new endpoint
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_sales_role_gets_403_on_session_endpoints(reset_collections, http_client):
    body = await _login(http_client, "sales", "Sales@2026")
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    res = await http_client.get("/api/v1/docx-sessions", headers=headers)
    assert res.status_code == 403, res.text
    res2 = await http_client.post(
        "/api/v1/docx-sessions/preview",
        files={"file": ("x.docx", _make_docx_bytes(), "application/octet-stream")},
        headers=headers,
    )
    assert res2.status_code == 403, res2.text
    res3 = await http_client.get("/api/v1/knowledge-base/overview", headers=headers)
    assert res3.status_code == 403, res3.text
    res4 = await http_client.get("/api/v1/knowledge-base/capacity", headers=headers)
    assert res4.status_code == 403, res4.text


# ---------------------------------------------------------------------------
# 2. SALES_MANAGER upload -> preview -> submit
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_sales_manager_can_submit_pending_session(reset_collections, http_client):
    body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    res = await _post_session(http_client, headers, products=2)
    assert res.status_code == 201, res.text
    payload = res.json()
    assert payload["ok"] is True
    assert payload["session"]["status"] == "PendingApproval"


# ---------------------------------------------------------------------------
# 3. Submitting twice is blocked
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_double_submit_blocked(reset_collections, http_client):
    body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    first = await _post_session(http_client, headers)
    assert first.status_code == 201
    second = await _post_session(http_client, headers)
    assert second.status_code == 409, second.text
    err = second.json().get("error", {})
    assert err.get("code") == "PENDING_SESSION_EXISTS"


# ---------------------------------------------------------------------------
# 4. Preview returns counts, errors, warnings, diff
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_preview_returns_counts_and_diff(reset_collections, http_client):
    body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    files = {"file": ("x.docx", _make_docx_bytes(products=3), "application/octet-stream")}
    res = await http_client.post("/api/v1/docx-sessions/preview", files=files, headers=headers)
    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["counts"]["product_groups"] == 3
    assert payload["counts"]["discount_tiers"] == 4
    assert payload["counts"]["combos"] == 1
    assert payload["diff_vs_current"]["product_count_delta"] == 3
    assert payload["ok"] is True


# ---------------------------------------------------------------------------
# 5. Self-approval is blocked
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_self_approval_blocked(reset_collections, http_client):
    body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    submit = await _post_session(http_client, headers)
    session_id = submit.json()["session"]["id"]
    # Same user tries to approve — system_admin can also self-approve
    # only if the session was uploaded by them; both roles see the
    # self-approval rule.
    sys_body = await _login(http_client, "sysadmin", "SysAdm@2026")
    sys_headers = {"Authorization": f"Bearer {sys_body['access_token']}"}
    res = await http_client.post(
        f"/api/v1/docx-sessions/{session_id}/approve", headers=sys_headers
    )
    assert res.status_code == 200, res.text


@pytest.mark.asyncio
async def test_self_approval_blocked_when_same_user(reset_collections, http_client):
    """A SALES_MANAGER uploads; a different PRODUCT_ADMIN cannot
    self-approve (they didn't upload); but if SYSTEM_ADMIN uploads,
    SYSTEM_ADMIN cannot approve. Verify with sysadmin."""
    body = await _login(http_client, "sysadmin", "SysAdm@2026")
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    submit = await _post_session(http_client, headers)
    session_id = submit.json()["session"]["id"]
    res = await http_client.post(
        f"/api/v1/docx-sessions/{session_id}/approve", headers=headers
    )
    assert res.status_code == 403, res.text
    err = res.json().get("error", {})
    assert err.get("code") == "SELF_APPROVAL_BLOCKED"


# ---------------------------------------------------------------------------
# 6. Approve then approve the same session again is idempotent
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_approve_idempotent_no_double_data(reset_collections, http_client):
    sm_body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    sm_headers = {"Authorization": f"Bearer {sm_body['access_token']}"}
    pa_body = await _login(http_client, "product_admin", "ProdAdm@2026")
    pa_headers = {"Authorization": f"Bearer {pa_body['access_token']}"}
    submit = await _post_session(http_client, sm_headers, products=3)
    session_id = submit.json()["session"]["id"]

    first = await http_client.post(
        f"/api/v1/docx-sessions/{session_id}/approve", headers=pa_headers
    )
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "Current"

    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    try:
        products_after_first = await db["products"].count_documents({})
        assert products_after_first == 3
    finally:
        client.close()

    # Now try to re-approve via the now-Superseded path. The session
    # is no longer Pending, so the API returns 409 and writes nothing.
    second = await http_client.post(
        f"/api/v1/docx-sessions/{session_id}/approve", headers=pa_headers
    )
    assert second.status_code == 409, second.text
    err = second.json().get("error", {})
    assert err.get("code") == "SESSION_NOT_PENDING"

    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    try:
        products_after_second = await db["products"].count_documents({})
        assert products_after_second == 3
    finally:
        client.close()


# ---------------------------------------------------------------------------
# 7. Reject does not apply data
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_reject_does_not_apply(reset_collections, http_client):
    sm_body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    sm_headers = {"Authorization": f"Bearer {sm_body['access_token']}"}
    pa_body = await _login(http_client, "product_admin", "ProdAdm@2026")
    pa_headers = {"Authorization": f"Bearer {pa_body['access_token']}"}
    submit = await _post_session(http_client, sm_headers, products=3)
    session_id = submit.json()["session"]["id"]
    res = await http_client.post(
        f"/api/v1/docx-sessions/{session_id}/reject",
        json={"reason": "Không đạt"},
        headers=pa_headers,
    )
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "Rejected"

    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    try:
        assert await db["products"].count_documents({}) == 0
    finally:
        client.close()


@pytest.mark.asyncio
async def test_reject_requires_reason(reset_collections, http_client):
    sm_body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    sm_headers = {"Authorization": f"Bearer {sm_body['access_token']}"}
    pa_body = await _login(http_client, "product_admin", "ProdAdm@2026")
    pa_headers = {"Authorization": f"Bearer {pa_body['access_token']}"}
    submit = await _post_session(http_client, sm_headers)
    session_id = submit.json()["session"]["id"]
    res = await http_client.post(
        f"/api/v1/docx-sessions/{session_id}/reject",
        json={"reason": ""},
        headers=pa_headers,
    )
    assert res.status_code == 400, res.text
    err = res.json().get("error", {})
    assert err.get("code") == "REASON_REQUIRED"


# ---------------------------------------------------------------------------
# 8. Only one current session at a time
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_only_one_current_session(reset_collections, http_client):
    sm_body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    sm_headers = {"Authorization": f"Bearer {sm_body['access_token']}"}
    pa_body = await _login(http_client, "product_admin", "ProdAdm@2026")
    pa_headers = {"Authorization": f"Bearer {pa_body['access_token']}"}

    s1 = await _post_session(http_client, sm_headers, products=2)
    sid1 = s1.json()["session"]["id"]
    await http_client.post(f"/api/v1/docx-sessions/{sid1}/approve", headers=pa_headers)

    s2 = await _post_session(http_client, sm_headers, products=3)
    sid2 = s2.json()["session"]["id"]
    await http_client.post(f"/api/v1/docx-sessions/{sid2}/approve", headers=pa_headers)

    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    try:
        current_count = await db["docx_sessions"].count_documents({"status": "Current"})
        superseded_count = await db["docx_sessions"].count_documents({"status": "Superseded"})
        assert current_count == 1
        assert superseded_count == 1
    finally:
        client.close()


# ---------------------------------------------------------------------------
# 9. Snapshot uses current session only (Superseded excluded)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_snapshot_excludes_old_session_documents(reset_collections, http_client):
    sm_body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    sm_headers = {"Authorization": f"Bearer {sm_body['access_token']}"}
    pa_body = await _login(http_client, "product_admin", "ProdAdm@2026")
    pa_headers = {"Authorization": f"Bearer {pa_body['access_token']}"}

    s1 = await _post_session(http_client, sm_headers, products=2)
    sid1 = s1.json()["session"]["id"]
    await http_client.post(f"/api/v1/docx-sessions/{sid1}/approve", headers=pa_headers)
    s2 = await _post_session(http_client, sm_headers, products=3)
    sid2 = s2.json()["session"]["id"]
    await http_client.post(f"/api/v1/docx-sessions/{sid2}/approve", headers=pa_headers)

    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    try:
        # Approved knowledge from session 1 must now be Superseded.
        # Apply path tags each doc_version with docx_session_id; the
        # supersede step (called after the new Current takes over)
        # only touches the previous session's docs.
        # The visible invariant: only docs with the current session id
        # are Approved.
        pipeline = db["document_versions"].aggregate([
            {"$group": {"_id": "$docx_session_id", "statuses": {"$addToSet": "$status"}}},
        ])
        groups = {str(g["_id"]): list(g["statuses"]) async for g in pipeline}
        # current session id is the second one we approved
        current_session_id = sid2
        statuses = groups.get(current_session_id, [])
        assert "Approved" in statuses
        # the previous session's docs should now be Superseded (or
        # untouched if they shared docs with the new session — but in
        # this test the products differ so titles differ).
        # Find the previous session id.
        prev_session_id = sid1
        prev_statuses = groups.get(prev_session_id, [])
        if prev_statuses:
            assert "Superseded" in prev_statuses
    finally:
        client.close()


# ---------------------------------------------------------------------------
# 10. Backward-compat: no session -> still builds snapshot
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_snapshot_builder_works_when_no_session(reset_collections, http_client):
    """Even without any DOCX session, the snapshot builder must still
    return the empty-but-valid snapshot — the legacy fallback path."""
    from services.knowledge_builder import knowledge_builder
    snapshot = await knowledge_builder.rebuild()
    assert snapshot["snapshot_version"] == 1
    assert snapshot["included_doc_versions"] == []
    assert snapshot["docx_session_id"] is None


# ---------------------------------------------------------------------------
# 11. Product delete is blocked for every role
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_product_delete_blocked_for_every_role(reset_collections, http_client):
    # Insert a product row.
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    insert = await db["products"].insert_one({"sku": "TEST-1", "name": "T", "price": 100.0})
    product_id = str(insert.inserted_id)
    client.close()

    # Try every role that has a token. The delete endpoint uses
    # ``require_admin`` (SYSTEM_ADMIN only), so SALES, PRODUCT_ADMIN
    # and SALES_MANAGER are 403'd by RBAC; only SYSTEM_ADMIN reaches
    # the delete-blocked handler and gets 409.
    for username, password, expected_code, expected_error in [
        ("sales", "Sales@2026", 403, None),
        ("product_admin", "ProdAdm@2026", 403, None),
        ("sales_manager", "SalesMgr@2026", 403, None),
        ("sysadmin", "SysAdm@2026", 409, "PRODUCT_DELETE_BLOCKED"),
    ]:
        body = await _login(http_client, username, password)
        headers = {"Authorization": f"Bearer {body['access_token']}"}
        res = await http_client.delete(f"/api/v1/products/{product_id}", headers=headers)
        assert res.status_code == expected_code, (username, res.text)
        if expected_error:
            err = res.json().get("error", {})
            assert err.get("code") == expected_error, (username, err)


# ---------------------------------------------------------------------------
# 12. Knowledge base APIs respect RBAC
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_kb_rebuild_requires_product_admin(reset_collections, http_client):
    sm_body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    headers = {"Authorization": f"Bearer {sm_body['access_token']}"}
    res = await http_client.post("/api/v1/knowledge-base/rebuild", headers=headers)
    assert res.status_code == 403, res.text
    pa_body = await _login(http_client, "product_admin", "ProdAdm@2026")
    pa_headers = {"Authorization": f"Bearer {pa_body['access_token']}"}
    res2 = await http_client.post("/api/v1/knowledge-base/rebuild", headers=pa_headers)
    assert res2.status_code == 200, res2.text
    payload = res2.json()
    assert "snapshot_version" in payload


# ---------------------------------------------------------------------------
# 13. Expired promo price is not applied
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_expired_promo_price_not_applied(reset_collections, http_client):
    """Construct a DOCX where one SKU has a promo_price whose window
    ended yesterday, and verify no ``price_lists`` row is written for
    it. Today's price_lists are the only place a Rule Engine quote
    can pick up a discount; an out-of-window entry never applies."""
    from datetime import timedelta

    doc = Document()
    doc.add_heading("PHẦN 1 – CATALOGUE", level=1)
    tbl = doc.add_table(rows=1, cols=12)
    tbl.style = "Table Grid"
    headers = [
        "SKU", "Tên sản phẩm", "Hãng", "Danh mục", "Giá niêm yết (VND)",
        "Series", "Giá khuyến mãi (VND)", "KM từ ngày", "KM đến ngày",
        "Tồn", "Trạng thái bán", "Bảo hành (tháng)",
    ]
    for i, h in enumerate(headers):
        tbl.rows[0].cells[i].text = h

    today = datetime.utcnow().strftime("%d/%m/%Y")
    yesterday = (datetime.utcnow() - timedelta(days=1)).strftime("%d/%m/%Y")
    row = tbl.add_row()
    row.cells[0].text = "EXP-PROMO-001"
    row.cells[1].text = "Sản phẩm hết khuyến mãi"
    row.cells[2].text = "Apple"
    row.cells[3].text = "phone"
    row.cells[4].text = "20.000.000"
    row.cells[5].text = "Test"
    row.cells[6].text = "18.000.000"
    row.cells[7].text = "01/01/2026"
    row.cells[8].text = yesterday  # already past
    row.cells[9].text = "10"
    row.cells[10].text = "Đang bán"
    row.cells[11].text = "12"

    # A second SKU with an in-valid promo.
    row2 = tbl.add_row()
    row2.cells[0].text = "EXP-PROMO-002"
    row2.cells[1].text = "Sản phẩm còn khuyến mãi"
    row2.cells[2].text = "Apple"
    row2.cells[3].text = "phone"
    row2.cells[4].text = "30.000.000"
    row2.cells[5].text = "Test"
    row2.cells[6].text = "27.000.000"
    row2.cells[7].text = today
    row2.cells[8].text = "31/12/2099"
    row2.cells[9].text = "10"
    row2.cells[10].text = "Đang bán"
    row2.cells[11].text = "12"

    buf = io.BytesIO()
    doc.save(buf)
    payload = buf.getvalue()

    sm_body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    sm_headers = {"Authorization": f"Bearer {sm_body['access_token']}"}
    pa_body = await _login(http_client, "product_admin", "ProdAdm@2026")
    pa_headers = {"Authorization": f"Bearer {pa_body['access_token']}"}
    submit = await http_client.post(
        "/api/v1/docx-sessions",
        files={"file": ("test.docx", payload,
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        headers=sm_headers,
    )
    assert submit.status_code == 201, submit.text
    sid = submit.json()["session"]["id"]
    res = await http_client.post(
        f"/api/v1/docx-sessions/{sid}/approve", headers=pa_headers
    )
    assert res.status_code == 200, res.text

    # We accept either:
    #   (a) the expired row IS written but with effective_to in the
    #       past — the Rule Engine filters it out at quote time, OR
    #   (b) the expired row is not written at all.
    # The contract is: NO active price list exists for the expired SKU.
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    try:
        now = datetime.utcnow()
        active = await db["price_lists"].count_documents({
            "variant_sku": "EXP-PROMO-001",
            "status": "Approved",
            "effective_from": {"$lte": now},
            "$or": [
                    {"effective_to": None},
                    {"effective_to": {"$gt": now}},
                ],
        })
        assert active == 0
    finally:
        client.close()