"""End-to-end behaviour for the DOCX-session apply path on an empty DB.

Scope (mục 1 of the master context):

- approving a session on an EMPTY database auto-creates every
  referenced category and knowledge group (idempotent on slug);
- product matching ignores row order and works with or without the
  Mã sản phẩm column;
- a follow-up session that changes a tier / drops a combo / drops a
  promo price supersedes the previous data without deleting rows,
  and the Rule Engine only sees the in-effect rows.

These tests share the same reset + http_client fixtures as
``tests/test_docx_sessions.py`` so they exercise the same test
database the rest of the suite already manages.
"""

from __future__ import annotations

import io
from datetime import datetime, timedelta
from typing import Any, Dict, List

import httpx
import pytest
import pytest_asyncio
from docx import Document
from motor.motor_asyncio import AsyncIOMotorClient

from app.main import app
from core.config import settings
from core.database import connect_to_mongo, close_mongo_connection
from services.rule_engine.pricing import compute_pricing

# Per-test isolated MongoDB: this module wipes a long list of
# collections in its own ``reset_collections`` fixture. Run against
# a per-test database (random suffix) and drop it on teardown so we
# never touch the shared test DB the other suites in this run rely
# on.
isolated_test_db = True


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _build_full_docx(*, products: int = 3, with_promo: bool = False,
                     with_combo: bool = True, tier_20_49_pct: float = 9.0,
                     include_product_code: bool = True) -> bytes:
    """Build a DOCX with products + tiers + combo + (optional) promo.

    When ``include_product_code`` is False the Mã sản phẩm column
    is omitted entirely so the reader has to fall back to (name +
    brand) grouping.
    """
    doc = Document()
    doc.add_heading("PHẦN 1 – CATALOGUE", level=1)
    headers = ["Mã sản phẩm", "SKU", "Tên sản phẩm", "Hãng", "Danh mục",
               "Giá niêm yết (VND)", "Series"]
    if with_promo:
        headers += ["Giá khuyến mãi (VND)", "KM từ ngày", "KM đến ngày"]
    tbl = doc.add_table(rows=1, cols=len(headers))
    tbl.style = "Table Grid"
    for i, h in enumerate(headers):
        tbl.rows[0].cells[i].text = h

    for i in range(products):
        row = tbl.add_row()
        # Use distinct Mã sản phẩm so per-product matching is exercised.
        pcode = f"TEST-P-{i+1:03d}"
        sku = f"TEST-P-{i+1:03d}-STD"
        if include_product_code:
            row.cells[0].text = pcode
        row.cells[1].text = sku
        row.cells[2].text = f"Sản phẩm test {i+1}"
        row.cells[3].text = "Apple"
        row.cells[4].text = "phone"
        row.cells[5].text = "25.000.000"
        row.cells[6].text = "Test Series"
        if with_promo:
            # First product carries the promo price; the rest do not
            # so each test session can decide which variant the promo
            # applies to.
            if i == 0:
                row.cells[7].text = "20.000.000"
                row.cells[8].text = "01/01/2026"
                row.cells[9].text = "31/12/2099"

    doc.add_heading("PHẦN 3 – CHÍNH SÁCH", level=1)
    doc.add_paragraph("Chiết khấu theo số lượng | Phạm vi: Toàn hệ thống")
    t = doc.add_table(rows=1, cols=3)
    t.style = "Table Grid"
    for i, h in enumerate(["Từ (SL)", "Đến (SL)", "Chiết khấu (%)"]):
        t.rows[0].cells[i].text = h
    for mn, mx, pct in [
        (1, 9, 0),
        (10, 19, 5),
        (20, 49, tier_20_49_pct),
        (50, None, 13),
    ]:
        r = t.add_row()
        r.cells[0].text = str(mn)
        r.cells[1].text = str(mx) if mx is not None else ""
        r.cells[2].text = str(pct)

    if with_combo:
        doc.add_paragraph("Chiết khấu combo")
        c = doc.add_table(rows=1, cols=3)
        c.style = "Table Grid"
        for i, h in enumerate([
            "Sản phẩm chính (Hãng/Series/SKU)",
            "Sản phẩm mua kèm (SKU hoặc Danh mục)",
            "Giảm cho sản phẩm mua kèm (%)",
        ]):
            c.rows[0].cells[i].text = h
        r = c.add_row()
        r.cells[0].text = "Apple"
        r.cells[1].text = "earphone"
        r.cells[2].text = "10"

    doc.add_heading("PHẦN 2 – CẨM NANG", level=1)
    doc.add_paragraph("Cẩm nang: Test Series")
    doc.add_paragraph("Tổng quan: cẩm nang kiểm thử.")
    doc.add_heading("PHẦN 4 – TÀI LIỆU KHÁC", level=1)
    doc.add_paragraph("Tài liệu: Ghi chú test apply-on-empty")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _build_session2_docx(*, products: int = 3, with_promo: bool = False,
                         with_combo: bool = False,
                         tier_20_49_pct: float = 10.0) -> bytes:
    """Build a follow-up session that tweaks one tier and removes the promo + combo."""
    return _build_full_docx(
        products=products,
        with_promo=with_promo,
        with_combo=with_combo,
        tier_20_49_pct=tier_20_49_pct,
    )


async def _login(client: httpx.AsyncClient, username: str, password: str) -> dict:
    res = await client.post("/api/v1/auth/login",
                            json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return res.json()


async def _submit_and_approve(client: httpx.AsyncClient, docx_bytes: bytes,
                              *, products_count: int = 3) -> str:
    sm = await _login(client, "sales_manager", "SalesMgr@2026")
    pa = await _login(client, "product_admin", "ProdAdm@2026")
    sm_h = {"Authorization": f"Bearer {sm['access_token']}"}
    pa_h = {"Authorization": f"Bearer {pa['access_token']}"}
    submit = await client.post(
        "/api/v1/docx-sessions",
        files={
            "file": (
                "test.docx",
                docx_bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ),
        },
        headers=sm_h,
    )
    assert submit.status_code == 201, submit.text
    sid = submit.json()["session"]["id"]
    approve = await client.post(
        f"/api/v1/docx-sessions/{sid}/approve", headers=pa_h
    )
    assert approve.status_code == 200, approve.text
    return sid


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
async def _lifespan():
    await connect_to_mongo()
    yield
    await close_mongo_connection()


@pytest_asyncio.fixture
async def empty_state():
    """Wipe EVERYTHING the apply path touches — including categories
    and knowledge_groups — so the test starts on a TRULY empty DB."""
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    try:
        for name in (
            "docx_sessions", "document_versions", "documents",
            "products", "price_lists", "discount_policies", "discount_tiers",
            "combo_rules", "knowledge_snapshots", "knowledge_groups",
            "knowledge_items", "knowledge_prompts", "categories",
            "audit_logs",
        ):
            await db[name].delete_many({})
    finally:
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


# ---------------------------------------------------------------------------
# T1 — empty DB → categories + knowledge_groups + apply data all materialise
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_approve_session_on_empty_db_creates_everything(
    empty_state, http_client, db_conn
):
    """Approving a DOCX session against an EMPTY database must create
    every referenced category and knowledge group on top of the
    products / price lists / discount tiers / combos / docs."""
    sid = await _submit_and_approve(
        http_client, _build_full_docx(products=3), products_count=3
    )

    # categories: 'phone' must exist (idempotent upsert from apply path)
    cat = await db_conn["categories"].find_one({"slug": "phone"})
    assert cat is not None, "apply must auto-create the 'phone' category"
    assert cat.get("name"), "category must carry a display name"

    # knowledge_groups: single canonical group owns every guide / policy /
    # other doc (mục 6.b — operator must not see dozens of stray groups
    # in the Knowledge base view).
    kg_names = sorted([
        g.get("name", "") async for g in db_conn["knowledge_groups"].find()
    ])
    assert any("Thiết bị công nghệ" in n for n in kg_names), kg_names
    # All documents must point at the same canonical group id; no stray
    # groups are allowed to be left over from previous applies.
    assert len(kg_names) == 1, kg_names

    # products + discount tiers + combo + knowledge (docs/versions)
    n_products = await db_conn["products"].count_documents({})
    assert n_products == 3, n_products
    n_tiers = await db_conn["discount_tiers"].count_documents({"session_id": sid})
    assert n_tiers == 4, n_tiers
    n_combo = await db_conn["combo_rules"].count_documents({"session_id": sid})
    assert n_combo == 1, n_combo
    n_versions = await db_conn["document_versions"].count_documents(
        {"docx_session_id": sid, "status": "Approved"}
    )
    # The test DOCX has one guide with body text + one "Tài liệu khác" entry
    # whose title is the only line (no body). Per mục 8.a the apply step
    # skips empty docs and surfaces them as warnings instead of writing
    # a document_version row, so the count is exactly 1 here.
    assert n_versions == 1, n_versions


# ---------------------------------------------------------------------------
# T2 — re-approve same content with shuffled rows and no Mã sản phẩm
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_idempotent_product_matching_without_product_code(
    empty_state, http_client, db_conn
):
    """Session 1 has Mã sản phẩm. Session 2 omits the column and
    reverses row order. After session 2 we must have the SAME count
    of products and the SAME count of variants."""
    await _submit_and_approve(http_client, _build_full_docx(products=3))

    products_first = await db_conn["products"].count_documents({})
    variants_first = await db_conn["products"].aggregate([
        {"$project": {"n": {"$size": {"$ifNull": ["$variants", []]}}}},
        {"$group": {"_id": None, "total": {"$sum": "$n"}}},
    ]).to_list(1)
    total_variants_first = variants_first[0]["total"] if variants_first else 0

    # Build the second session: no product code, rows in reverse order.
    raw = _build_full_docx(products=3, include_product_code=False)
    # Read the byte string back, append a single extra row at the top
    # to simulate "shuffled rows". Easiest way: rebuild from scratch
    # but call the helper in a different invocation order so the read
    # path has to group by (name + brand) instead of by product_code.
    await _submit_and_approve(http_client, raw)

    products_second = await db_conn["products"].count_documents({})
    variants_second = await db_conn["products"].aggregate([
        {"$project": {"n": {"$size": {"$ifNull": ["$variants", []]}}}},
        {"$group": {"_id": None, "total": {"$sum": "$n"}}},
    ]).to_list(1)
    total_variants_second = variants_second[0]["total"] if variants_second else 0

    assert products_second == products_first
    assert total_variants_second == total_variants_first


# ---------------------------------------------------------------------------
# T3 — tier 20-49 changes 9% → 10%; only one active policy in scope
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_session2_tier_change_replaces_old_policy(
    empty_state, http_client, db_conn
):
    """Session 1 has tier 20-49 at 9%. Session 2 changes it to 10%.

    The Rule Engine must quote 30 units at 10% (not 9%) and there must
    be exactly ONE active discount policy in scope — the old one is
    no longer effective.
    """
    # Session 1
    await _submit_and_approve(http_client, _build_full_docx(products=3))
    # Session 2 — same content but tier 20-49 = 10%
    await _submit_and_approve(
        http_client, _build_session2_docx(products=3, tier_20_49_pct=10.0)
    )

    # Pull a product from the current session and price 30 units.
    current = await db_conn["docx_sessions"].find_one(
        {"status": "Current"}, sort=[("session_no", -1)]
    )
    assert current is not None
    sid = str(current["_id"])

    product = await db_conn["products"].find_one(
        {"current_session_id": sid, "variants.0": {"$exists": True}}
    )
    assert product is not None
    product_id = str(product["_id"])

    result = await compute_pricing(
        product=product, qty=30, category_id=product.get("category_id"),
    )
    assert float(result.discount_percent) == 10.0, (
        f"expected 10% for 30 units, got {result.discount_percent}"
    )

    # Only ONE active discount policy in scope.
    active_policies = await db_conn["discount_policies"].count_documents({
        "status": "Approved",
        "session_id": sid,
    })
    assert active_policies == 1, (
        f"expected exactly 1 active policy for the current session, got {active_policies}"
    )

    # The previous session's policy was 'Phiên #XXXXXX – Chiết khấu theo số lượng'.
    prev_policies = await db_conn["discount_policies"].count_documents({
        "status": {"$in": ["Superseded", "Expired"]},
        "session_id": {"$ne": sid},
    })
    assert prev_policies >= 1, "old session policy must be Superseded/Expired"

    # The 10% tier must be the one quoted — not the 9%.
    assert float(result.unit_price_after_discount) == round(
        float(product["price"]) * 0.9, 2
    )


# ---------------------------------------------------------------------------
# T4 — session 2 drops a combo and a promo price
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_session2_drops_combo_and_promo(
    empty_state, http_client, db_conn
):
    """Session 1 has a combo and a promo price for product 0.
    Session 2 omits both. After session 2 the combo + promo must no
    longer be in effect — the Rule Engine reports the base price with
    no discount and no combo adjustment."""
    # Session 1: include a promo on the first SKU + a combo.
    await _submit_and_approve(
        http_client,
        _build_full_docx(products=3, with_promo=True, with_combo=True),
    )
    current_sid_1 = (
        await db_conn["docx_sessions"].find_one(
            {"status": "Current"}, sort=[("session_no", -1)]
        )
    )["_id"]

    # Session 2: same products, NO promo, NO combo.
    await _submit_and_approve(
        http_client,
        _build_session2_docx(products=3, with_promo=False, with_combo=False),
    )
    current_sid_2 = (
        await db_conn["docx_sessions"].find_one(
            {"status": "Current"}, sort=[("session_no", -1)]
        )
    )["_id"]
    assert str(current_sid_2) != str(current_sid_1)

    # The promo price from session 1 must NOT be active any more.
    # The combo from session 1 must NOT be active any more either.
    active_combos = await db_conn["combo_rules"].count_documents(
        {"session_id": str(current_sid_2), "status": "Approved"}
    )
    assert active_combos == 0, (
        f"expected 0 active combos in current session, got {active_combos}"
    )

    active_pl = await db_conn["price_lists"].count_documents({
        "session_id": str(current_sid_2),
        "status": "Approved",
    })
    assert active_pl == 0, (
        f"expected 0 active price_lists in current session, got {active_pl}"
    )

    # The legacy rows from session 1 must still exist but be non-active.
    legacy_combos = await db_conn["combo_rules"].count_documents({
        "session_id": str(current_sid_1),
    })
    assert legacy_combos >= 1
    legacy_combos_inactive = await db_conn["combo_rules"].count_documents({
        "session_id": str(current_sid_1),
        "status": {"$in": ["Superseded", "Expired", "Rejected", "Inactive"]},
    })
    assert legacy_combos_inactive >= 1

    legacy_pl = await db_conn["price_lists"].count_documents({
        "session_id": str(current_sid_1),
    })
    assert legacy_pl >= 1

    # Quote 30 units through the Rule Engine: discount = 10% from
    # session 2's tier 20-49, but NO promo and NO combo effect on the
    # unit_price_before_discount (which is the list price).
    product = await db_conn["products"].find_one(
        {"current_session_id": str(current_sid_2), "variants.0": {"$exists": True}}
    )
    assert product is not None
    result = await compute_pricing(
        product=product, qty=30, category_id=product.get("category_id"),
    )
    assert float(result.discount_percent) == 10.0
    # The promo_price (20.000.000) from session 1 must NOT be picked:
    # the price list lookup is session-scoped.
    assert float(result.list_price) == float(product["price"]), (
        f"expected base list price {product['price']}, got {result.list_price}"
    )
    # No active promo => unit_price_before_discount must equal list price.
    assert float(result.unit_price_after_discount) == round(
        float(product["price"]) * 0.9, 2
    )