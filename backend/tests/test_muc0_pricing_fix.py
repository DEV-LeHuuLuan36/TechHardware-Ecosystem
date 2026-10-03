"""Regression tests for mục 0 — discount tiers must survive a
catalogue-only follow-up session (fix(pricing): apply session
discount tiers).

The bug being guarded against:

- a session is approved with PHẦN 3 "Chiết khấu theo số lượng" — the
  Rule Engine picks tier 20–49 → 9% and quotes 819.000.000đ for 30 ×
  iPhone 18 Pro 256GB;
- a follow-up session is then approved with PHẦN 1 (catalogue) only
  and no tiers. The old ``_supersede_session_data`` blindly tagged
  every Approved policy from the previous session as Superseded, so
  the Rule Engine fell back to 0% and the next quote became
  900.000.000đ instead of 819.000.000đ.

The fix is in two parts:

1. ``_supersede_session_data`` is now selective — it only supersedes
   a section when the new session actually carries replacement data
   for that section. A catalogue-only session therefore leaves the
   previous session's discount policy in place.
2. ``list_for_marketing_target`` no longer requires system-wide
   approved document versions; instead it filters products by the
   current DOCX session (``current_session_id``), so the Marketing
   Studio picker shows the products the operator just approved.

The fixture is the real ``phien_hien_tai_dev.docx`` that ships in
``D:\\DoAn\\test-data\\`` (dev data, no PII). A copy is kept under
``tests/fixtures/`` for hermetic test runs.
"""

from __future__ import annotations

import asyncio
import io
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

import httpx
import pytest
import pytest_asyncio
from docx import Document
from motor.motor_asyncio import AsyncIOMotorClient

from app.main import app
from core.config import settings
from core.database import connect_to_mongo, close_mongo_connection
from services.rule_engine.pricing import compute_pricing

# Use a per-test isolated MongoDB database so this module's
# ``reset_collections`` fixture (which drops a long list of
# collections) cannot wipe the products / categories /
# discount_policies that the shared test DB's seed just wrote for
# other tests in the same pytest run.
isolated_test_db = True


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------
HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures" / "phien_hien_tai_dev.docx"


def _build_full_docx_with_tiers(
    *,
    products: int = 1,
    tier_20_49_pct: float = 9.0,
    include_combo: bool = True,
) -> bytes:
    """Tiny DOCX carrying PHẦN 1 (catalogue) + PHẦN 3 (4 discount
    tiers, optionally one combo). Used when a real fixture is too
    heavy for a unit test."""
    doc = Document()
    doc.add_heading("PHẦN 1 – CATALOGUE", level=1)
    headers = [
        "Mã sản phẩm", "SKU", "Tên sản phẩm", "Hãng", "Danh mục",
        "Giá niêm yết (VND)", "Series", "Trạng thái bán", "Bảo hành (tháng)",
    ]
    tbl = doc.add_table(rows=1, cols=len(headers))
    tbl.style = "Table Grid"
    for i, h in enumerate(headers):
        tbl.rows[0].cells[i].text = h
    for i in range(products):
        row = tbl.add_row()
        row.cells[0].text = f"TEST-P-{i+1:03d}"
        row.cells[1].text = f"TEST-P-{i+1:03d}-STD"
        row.cells[2].text = f"iPhone 18 Pro {i+1} 256GB"
        row.cells[3].text = "Apple"
        row.cells[4].text = "phone"
        row.cells[5].text = "30.000.000"
        row.cells[6].text = "iPhone 18 Pro"
        row.cells[7].text = "Đang bán"
        row.cells[8].text = "12"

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

    if include_combo:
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

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _build_catalogue_only_docx(*, products: int = 1) -> bytes:
    """DOCX with PHẦN 1 only — no tiers, no combos, no knowledge.
    Mirrors the situation that exposed the discount regression."""
    doc = Document()
    doc.add_heading("PHẦN 1 – CATALOGUE", level=1)
    headers = [
        "Mã sản phẩm", "SKU", "Tên sản phẩm", "Hãng", "Danh mục",
        "Giá niêm yết (VND)", "Series", "Trạng thái bán", "Bảo hành (tháng)",
        "Tồn kho",
    ]
    tbl = doc.add_table(rows=1, cols=len(headers))
    tbl.style = "Table Grid"
    for i, h in enumerate(headers):
        tbl.rows[0].cells[i].text = h
    for i in range(products):
        row = tbl.add_row()
        row.cells[0].text = f"CATONLY-P-{i+1:03d}"
        row.cells[1].text = f"CATONLY-P-{i+1:03d}-STD"
        row.cells[2].text = f"iPhone 18 Pro CatOnly {i+1} 256GB"
        row.cells[3].text = "Apple"
        row.cells[4].text = "phone"
        row.cells[5].text = "30.000.000"
        row.cells[6].text = "iPhone 18 Pro"
        row.cells[7].text = "Đang bán"
        row.cells[8].text = "12"
        row.cells[9].text = "10"
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


async def _login(client: httpx.AsyncClient, username: str, password: str) -> dict:
    res = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert res.status_code == 200, res.text
    return res.json()


async def _preview(
    client: httpx.AsyncClient,
    headers: Dict[str, str],
    blob: bytes,
    filename: str = "session.docx",
) -> Dict[str, Any]:
    res = await client.post(
        "/api/v1/docx-sessions/preview",
        files={
            "file": (
                filename,
                blob,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        headers=headers,
    )
    assert res.status_code == 200, res.text
    return res.json()


async def _submit(
    client: httpx.AsyncClient,
    headers: Dict[str, str],
    blob: bytes,
    filename: str = "session.docx",
) -> str:
    res = await client.post(
        "/api/v1/docx-sessions",
        files={
            "file": (
                filename,
                blob,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        headers=headers,
    )
    assert res.status_code == 201, res.text
    return res.json()["session"]["id"]


async def _approve(
    client: httpx.AsyncClient,
    headers: Dict[str, str],
    session_id: str,
) -> None:
    res = await client.post(
        f"/api/v1/docx-sessions/{session_id}/approve", headers=headers
    )
    assert res.status_code == 200, res.text


@pytest.fixture(autouse=True)
async def _lifespan():
    await connect_to_mongo()
    yield
    await close_mongo_connection()


@pytest_asyncio.fixture
async def reset_collections():
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    for name in (
        "docx_sessions", "document_versions", "documents",
        "products", "price_lists", "discount_policies", "discount_tiers",
        "combo_rules", "knowledge_snapshots", "knowledge_groups",
        "categories", "uploads", "audit_logs",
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
# 1. The phien_hien_tai_dev.docx fixture still exists and is the real
#    dev file (size 156159 bytes, contains "Chiết khấu theo số lượng").
# ---------------------------------------------------------------------------
def test_phien_hien_tai_dev_fixture_present():
    assert FIXTURE.exists(), f"missing fixture: {FIXTURE}"
    assert FIXTURE.stat().st_size > 50_000, "fixture unexpectedly small"
    raw = FIXTURE.read_bytes()
    # unzip and grep the text body for the discount policy header
    import zipfile, re
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        body = z.read("word/document.xml").decode("utf-8", errors="replace")
    text = re.sub(r"<[^>]+>", " ", body)
    text = re.sub(r"\s+", " ", text)
    assert "Chiết khấu theo số lượng" in text, text[:2000]
    assert "Từ (SL)" in text


# ---------------------------------------------------------------------------
# 2. End-to-end regression: a session that carries tiers + a follow-up
#    catalogue-only session must keep the original tiers alive, so the
#    Rule Engine still quotes 30 × iPhone 18 Pro 256GB at 9% /
#    819.000.000đ.
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_catalogue_only_followup_keeps_discount_tiers(
    reset_collections, http_client
):
    sm = await _login(http_client, "sales_manager", "SalesMgr@2026")
    pa = await _login(http_client, "product_admin", "ProdAdm@2026")
    sm_h = {"Authorization": f"Bearer {sm['access_token']}"}
    pa_h = {"Authorization": f"Bearer {pa['access_token']}"}

    # Step 1: submit + approve a full session with 4 tiers.
    blob_with_tiers = _build_full_docx_with_tiers(products=1)
    preview = await _preview(http_client, sm_h, blob_with_tiers, "full.docx")
    assert preview["counts"]["discount_tiers"] == 4, preview["counts"]
    sid1 = await _submit(http_client, sm_h, blob_with_tiers, "full.docx")
    await _approve(http_client, pa_h, sid1)

    # Rule Engine should now apply 9% to qty=30.
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    try:
        product = await db["products"].find_one(
            {"name": {"$regex": "iPhone 18 Pro", "$options": "i"}}
        )
        assert product is not None, "no product applied from session 1"
        variant = (product.get("variants") or [])[0]
        result = await compute_pricing(product=product, qty=30)
        assert result.discount_percent == 9.0, result
        assert result.unit_price_after_discount == 27_300_000.0, result
        assert result.total_price == 819_000_000.0, result
    finally:
        client.close()

    # Step 2: submit + approve a catalogue-only follow-up. The new
    # session must NOT take the existing tiers down.
    blob_cat_only = _build_catalogue_only_docx(products=1)
    preview2 = await _preview(http_client, sm_h, blob_cat_only, "catonly.docx")
    assert preview2["counts"]["discount_tiers"] == 0, preview2["counts"]
    sid2 = await _submit(http_client, sm_h, blob_cat_only, "catonly.docx")
    await _approve(http_client, pa_h, sid2)

    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    try:
        # The original product is still there, still quotable.
        product = await db["products"].find_one(
            {"name": {"$regex": "iPhone 18 Pro 1 256GB", "$options": "i"}}
        )
        assert product is not None
        result = await compute_pricing(product=product, qty=30)
        assert result.discount_percent == 9.0, (
            "expected 9% to survive the catalogue-only follow-up session, "
            f"got {result.discount_percent}"
        )
        assert result.total_price == 819_000_000.0, result
        # The previous discount policy must NOT be Superseded.
        old_policy = await db["discount_policies"].find_one(
            {"session_id": sid1}
        )
        assert old_policy is not None
        assert old_policy.get("status") == "Approved", (
            f"old policy was tagged {old_policy.get('status')!r} — "
            "catalogue-only follow-up must not supersede it"
        )
    finally:
        client.close()


# ---------------------------------------------------------------------------
# 3. End-to-end on the real phien_hien_tai_dev.docx fixture: load,
#    submit, approve, then call the public quote endpoint. Assert the
#    Rule Engine returns 9% / 819.000.000đ for 30 × iPhone 18 Pro 256GB.
#    Also assert the assistant's context builder (F-block) carries the
#    same numbers so the LLM cannot drift from the canonical figures.
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_phien_hien_tai_dev_real_quote_9pct_819m(
    reset_collections, http_client
):
    assert FIXTURE.exists(), "fixture missing — run from a clean tree"
    blob = FIXTURE.read_bytes()

    sm = await _login(http_client, "sales_manager", "SalesMgr@2026")
    pa = await _login(http_client, "product_admin", "ProdAdm@2026")
    sm_h = {"Authorization": f"Bearer {sm['access_token']}"}
    pa_h = {"Authorization": f"Bearer {pa['access_token']}"}
    sales = await _login(http_client, "sales", "Sales@2026")
    sales_h = {"Authorization": f"Bearer {sales['access_token']}"}

    # The fixture includes products + tiers + PHẦN 3 in the dev
    # file. We trust the file content but sanity-check via preview.
    preview = await _preview(http_client, sm_h, blob, "phien_hien_tai_dev.docx")
    assert preview["counts"]["discount_tiers"] >= 4, preview["counts"]
    assert preview["counts"]["products"] >= 30, preview["counts"]

    sid = await _submit(http_client, sm_h, blob, "phien_hien_tai_dev.docx")
    await _approve(http_client, pa_h, sid)
    # Allow the approve path's follow-up ``knowledge_builder.rebuild()``
    # to finish and flush its new snapshot row before the assertions.
    # Without this sleep, ``get_latest()`` may return the previous
    # snapshot (or no policy rows yet) on a fast host.
    await asyncio.sleep(0.5)

    # Hit the public quote endpoint — 30 × iPhone 18 Pro 256GB.
    res = await http_client.post(
        "/api/v1/sales-tools/quote/compute",
        json={"query": "iPhone 18 Pro 256GB", "qty": 30},
        headers=sales_h,
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["qty"] == 30
    assert body["discount_percent"] == 9.0, body
    assert body["unit_price_before_discount"] == 30_000_000.0, body
    assert body["unit_price_after_discount"] == 27_300_000.0, body
    assert body["total_price"] == 819_000_000.0, body
    assert body["selected_tier"] is not None
    assert body["selected_tier"]["percent"] == 9.0

    # Context builder (F-block) must surface the same canonical
    # numbers so the post-validator and the LLM never drift.
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    try:
        product = await db["products"].find_one(
            {"name": {"$regex": "^iPhone 18 Pro 256GB$", "$options": "i"}}
        )
        assert product is not None
        from services.context_assembly.collector import collect
        from services.context_assembly.extractor import extract
        from repositories.knowledge_snapshots import knowledge_snapshot_repo

        snap = await knowledge_snapshot_repo.get_latest()
        # Force qty=30 so the F-block matches the 20–49 tier and emits
        # the 9% discount line. ``extract("iPhone 18 Pro 256GB")``
        # defaults to qty=1 because no integer appears in the string.
        ents = extract("iPhone 18 Pro 256GB")
        ents.qty = 30
        plan = await collect(
            snapshot=snap,
            entities=ents,
            count_tokens=lambda t: max(1, len(t) // 4),
            product_keywords_hint=["iPhone 18 Pro"],
        )
        f_text = plan.F
        # The F-block renders prices in VND (dot-grouped). The
        # 30.000.000 figure must appear at least once; the 9% line
        # must also appear.
        assert "30.000.000" in f_text, f_text
        assert "9%" in f_text, f_text
        assert "819.000.000" in f_text, f_text
        # The structured pricing_results carry the canonical numbers
        # for the post-validator to use (no regex hacks). Look up
        # the iPhone 18 Pro 256GB row specifically — ``[0]`` would be
        # the first product in plan.R which may be an accessory.
        assert plan.F_pricing_results, "expected at least one PricingResult"
        primary = next(
            (
                r for r in plan.F_pricing_results
                if float(getattr(r, "list_price", 0) or 0) == 30_000_000.0
            ),
            None,
        )
        assert primary is not None, (
            f"iPhone 18 Pro 256GB pricing result not in F; "
            f"got {[(r.product_id, r.list_price) for r in plan.F_pricing_results]}"
        )
        assert primary.discount_percent == 9.0
        assert primary.total_price == 819_000_000.0
    finally:
        client.close()


# ---------------------------------------------------------------------------
# 4. Marketing product picker is filtered by the current DOCX session
#    and shows the products the current session just brought in.
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_marketing_picker_uses_current_session(
    reset_collections, http_client
):
    sm = await _login(http_client, "sales_manager", "SalesMgr@2026")
    pa = await _login(http_client, "product_admin", "ProdAdm@2026")
    sm_h = {"Authorization": f"Bearer {sm['access_token']}"}
    pa_h = {"Authorization": f"Bearer {pa['access_token']}"}
    sales = await _login(http_client, "sales", "Sales@2026")
    sales_h = {"Authorization": f"Bearer {sales['access_token']}"}

    # Session 1: 2 products, no tiers, no knowledge.
    sid1 = await _submit(
        http_client, sm_h, _build_catalogue_only_docx(products=2), "a.docx"
    )
    await _approve(http_client, pa_h, sid1)

    res = await http_client.get("/api/v1/content/products", headers=sales_h)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["excluded"]["no_current_session"] == 0
    # Exactly the products from session 1 are eligible.
    names = sorted(p["name"] for p in body["items"])
    assert any("iPhone 18 Pro CatOnly 1" in n for n in names), names
    assert any("iPhone 18 Pro CatOnly 2" in n for n in names), names

    # Session 2: same shape, still catalogue-only. Picker should now
    # show those 1 product (session 1's products are no longer in
    # the current session).
    sid2 = await _submit(
        http_client, sm_h, _build_catalogue_only_docx(products=1), "b.docx"
    )
    await _approve(http_client, pa_h, sid2)

    res = await http_client.get("/api/v1/content/products", headers=sales_h)
    body = res.json()
    names = sorted(p["name"] for p in body["items"])
    # Session 1 had 2 products; session 2 has 1. After session 2
    # becomes current, the picker must show the session 2 product and
    # exclude the session 1 products as "no_current_session".
    assert any("iPhone 18 Pro CatOnly 1" in n for n in names), names
    assert all("CatOnly 2" not in n for n in names), names
    assert body["excluded"]["no_current_session"] >= 1
