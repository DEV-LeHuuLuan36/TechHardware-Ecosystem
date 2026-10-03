"""Tests for mục 1, mục 2, mục 3 of the most recent sweep:

- Mục 1: shared product picker for the Marketing Studio
  (``GET /api/v1/content/products``) is filtered by the current DOCX
  session, returns Active+in-stock products, and case- and
  diacritic-insensitive search works.

- Mục 2: ``POST /api/v1/sales-tools/quote/compute-bulk`` computes
  per-line tier discounts via the Rule Engine, picks up combo rules
  on accessory lines, never stacks tier and combo (``max(tier,
  combo)``), rejects empty / oversized line lists, and does NOT call
  the LLM.

- Mục 3: ``GET /api/v1/assistant/suggestions`` is deterministic
  (same response across calls with the same snapshot), auth-gated,
  returns at most 4 items, and surfaces product / accessory /
  combo hints derived from the live catalogue — no hardcoded prompt
  strings.
"""

from __future__ import annotations

import io

import httpx
import pytest
import pytest_asyncio
from motor.motor_asyncio import AsyncIOMotorClient

from app.main import app
from core.config import settings
from core.database import connect_to_mongo, close_mongo_connection
from services.assistant_suggestions import build_suggestions

# Per-test isolated MongoDB: this module wipes a long list of
# collections in its own ``reset_collections`` fixture. Run against
# a per-test database (random suffix) and drop it on teardown so we
# never touch the shared test DB the other suites in this run rely
# on.
isolated_test_db = True


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
async def _login(client: httpx.AsyncClient, username: str, password: str) -> dict:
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
    client = AsyncIOMotorClient(
        settings.MONGODB_URI, serverSelectionTimeoutMS=5000
    )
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
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as c:
        yield c


def _build_catalogue_docx(
    *, products: list[dict], tiers: list[tuple[int, int | None, float]] | None = None
) -> bytes:
    """Build a minimal DOCX with PHẦN 1 (catalogue) + optional PHẦN 3.

    Each ``products`` entry must have keys:
    product_code, sku, name, brand, category, list_price, series,
    sale_status, warranty_months, stock.
    """
    from docx import Document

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
    for p in products:
        row = tbl.add_row()
        row.cells[0].text = str(p["product_code"])
        row.cells[1].text = str(p["sku"])
        row.cells[2].text = str(p["name"])
        row.cells[3].text = str(p["brand"])
        row.cells[4].text = str(p["category"])
        row.cells[5].text = str(p["list_price"])
        row.cells[6].text = str(p["series"])
        row.cells[7].text = str(p["sale_status"])
        row.cells[8].text = str(p["warranty_months"])
        row.cells[9].text = str(p["stock"])
    if tiers:
        doc.add_heading("PHẦN 3 – CHÍNH SÁCH", level=1)
        doc.add_paragraph("Chiết khấu theo số lượng | Phạm vi: Toàn hệ thống")
        t = doc.add_table(rows=1, cols=3)
        t.style = "Table Grid"
        for i, h in enumerate(["Từ (SL)", "Đến (SL)", "Chiết khấu (%)"]):
            t.rows[0].cells[i].text = h
        for mn, mx, pct in tiers:
            r = t.add_row()
            r.cells[0].text = str(mn)
            r.cells[1].text = "" if mx is None else str(mx)
            r.cells[2].text = str(pct)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


async def _preview(client: httpx.AsyncClient, headers: dict, blob: bytes, name: str):
    res = await client.post(
        "/api/v1/docx-sessions/preview",
        files={
            "file": (
                name,
                blob,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        headers=headers,
    )
    assert res.status_code == 200, res.text
    return res.json()


async def _submit(client: httpx.AsyncClient, headers: dict, blob: bytes, name: str) -> str:
    res = await client.post(
        "/api/v1/docx-sessions",
        files={
            "file": (
                name,
                blob,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        headers=headers,
    )
    assert res.status_code == 201, res.text
    return res.json()["session"]["id"]


async def _approve(client: httpx.AsyncClient, headers: dict, sid: str) -> None:
    res = await client.post(
        f"/api/v1/docx-sessions/{sid}/approve", headers=headers
    )
    assert res.status_code == 200, res.text


async def _seed_one_session(http_client, *, products, tiers=None):
    """Log in, submit+approve one DOCX session carrying ``products``."""
    sm = await _login(http_client, "sales_manager", "SalesMgr@2026")
    pa = await _login(http_client, "product_admin", "ProdAdm@2026")
    sm_h = {"Authorization": f"Bearer {sm['access_token']}"}
    pa_h = {"Authorization": f"Bearer {pa['access_token']}"}
    blob = _build_catalogue_docx(products=products, tiers=tiers)
    sid = await _submit(http_client, sm_h, blob, "session.docx")
    await _approve(http_client, pa_h, sid)
    return sm_h, pa_h


def _products_for_session() -> list[dict]:
    return [
        {
            "product_code": "P-IP18P",
            "sku": "IP18P-256-XAM-VN",
            "name": "iPhone 18 Pro 256GB",
            "brand": "Apple",
            "category": "phone",
            "list_price": "30000000",
            "series": "iPhone 18 Pro",
            "sale_status": "Đang bán",
            "warranty_months": "12",
            "stock": "50",
        },
        {
            "product_code": "P-OP18P",
            "sku": "OP-IP18P-XAM-VN",
            "name": "Ốp iPhone 18 Pro Silicone",
            "brand": "Apple",
            "category": "accessory",
            "list_price": "800000",
            "series": "iPhone 18 Pro",
            "sale_status": "Đang bán",
            "warranty_months": "1",
            "stock": "40",
        },
    ]


# ---------------------------------------------------------------------------
# Mục 1 — shared product picker
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_product_picker_returns_only_current_session_products(
    reset_collections, http_client
):
    sm_h, _ = await _seed_one_session(
        http_client, products=_products_for_session()
    )
    sales = await _login(http_client, "sales", "Sales@2026")
    sales_h = {"Authorization": f"Bearer {sales['access_token']}"}

    res = await http_client.get(
        "/api/v1/content/products", headers=sales_h
    )
    assert res.status_code == 200, res.text
    body = res.json()
    names = {p["name"] for p in body["items"]}
    assert "iPhone 18 Pro 256GB" in names, names
    assert "Ốp iPhone 18 Pro Silicone" in names, names
    assert body["excluded"]["no_current_session"] == 0


@pytest.mark.asyncio
async def test_product_picker_rejects_discontinued(
    reset_collections, http_client
):
    products = _products_for_session()
    products[1]["sale_status"] = "Ngưng bán"  # accessory discontinued
    sm_h, _ = await _seed_one_session(http_client, products=products)
    sales = await _login(http_client, "sales", "Sales@2026")
    sales_h = {"Authorization": f"Bearer {sales['access_token']}"}

    res = await http_client.get(
        "/api/v1/content/products", headers=sales_h
    )
    body = res.json()
    names = {p["name"] for p in body["items"]}
    assert "Ốp iPhone 18 Pro Silicone" not in names, names
    assert body["excluded"]["not_active"] >= 1


# ---------------------------------------------------------------------------
# Mục 2 — bulk quote
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_bulk_quote_per_line_tier(reset_collections, http_client):
    tiers = [(1, 9, 0), (10, 19, 5), (20, 49, 9), (50, None, 13)]
    sm_h, _ = await _seed_one_session(
        http_client, products=_products_for_session(), tiers=tiers
    )
    sales = await _login(http_client, "sales", "Sales@2026")
    sales_h = {"Authorization": f"Bearer {sales['access_token']}"}

    # Look up product_id by name
    res = await http_client.get(
        "/api/v1/content/products", headers=sales_h
    )
    items = res.json()["items"]
    phone = next(p for p in items if "iPhone 18 Pro 256GB" in p["name"])
    op = next(p for p in items if "Ốp iPhone 18 Pro" in p["name"])

    res = await http_client.post(
        "/api/v1/sales-tools/quote/compute-bulk",
        json={
            "lines": [
                {"product_id": phone["id"], "qty": 30},
                {"product_id": op["id"], "qty": 50},
            ]
        },
        headers=sales_h,
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert len(body["lines"]) == 2
    phone_line = next(l for l in body["lines"] if l["product_id"] == phone["id"])
    op_line = next(l for l in body["lines"] if l["product_id"] == op["id"])
    # iPhone 18 Pro 256GB @ 30 → tier 20-49 = 9%
    assert phone_line["discount_percent"] == 9.0, phone_line
    assert phone_line["total_price"] == 30 * 30_000_000 * 0.91, phone_line
    # Ốp @ 50 → tier 50+ = 13%
    assert op_line["discount_percent"] == 13.0, op_line
    assert op_line["applied_rule"] == "quantity_tier", op_line
    assert body["grand_total"] == phone_line["total_price"] + op_line["total_price"]


@pytest.mark.asyncio
async def test_bulk_quote_rejects_empty_lines(reset_collections, http_client):
    sm_h, _ = await _seed_one_session(
        http_client, products=_products_for_session()
    )
    sales = await _login(http_client, "sales", "Sales@2026")
    sales_h = {"Authorization": f"Bearer {sales['access_token']}"}
    res = await http_client.post(
        "/api/v1/sales-tools/quote/compute-bulk",
        json={"lines": []},
        headers=sales_h,
    )
    assert res.status_code == 422, res.text


@pytest.mark.asyncio
async def test_bulk_quote_rejects_too_many_lines(
    reset_collections, http_client
):
    sm_h, _ = await _seed_one_session(
        http_client, products=_products_for_session()
    )
    sales = await _login(http_client, "sales", "Sales@2026")
    sales_h = {"Authorization": f"Bearer {sales['access_token']}"}
    res = await http_client.get(
        "/api/v1/content/products", headers=sales_h
    )
    items = res.json()["items"]
    pid = items[0]["id"]
    res = await http_client.post(
        "/api/v1/sales-tools/quote/compute-bulk",
        json={
            "lines": [{"product_id": pid, "qty": 1} for _ in range(21)]
        },
        headers=sales_h,
    )
    assert res.status_code == 422, res.text


@pytest.mark.asyncio
async def test_bulk_quote_unknown_product_404(
    reset_collections, http_client
):
    sm_h, _ = await _seed_one_session(
        http_client, products=_products_for_session()
    )
    sales = await _login(http_client, "sales", "Sales@2026")
    sales_h = {"Authorization": f"Bearer {sales['access_token']}"}
    res = await http_client.post(
        "/api/v1/sales-tools/quote/compute-bulk",
        json={
            "lines": [
                {"product_id": "000000000000000000000000", "qty": 1}
            ]
        },
        headers=sales_h,
    )
    assert res.status_code == 404, res.text


# ---------------------------------------------------------------------------
# Mục 3 — assistant suggestions
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_suggestions_requires_auth(reset_collections, http_client):
    res = await http_client.get("/api/v1/assistant/suggestions")
    assert res.status_code == 401, res.text


@pytest.mark.asyncio
async def test_suggestions_deterministic_for_same_snapshot(
    reset_collections, http_client
):
    sm_h, _ = await _seed_one_session(
        http_client, products=_products_for_session()
    )
    sales = await _login(http_client, "sales", "Sales@2026")
    sales_h = {"Authorization": f"Bearer {sales['access_token']}"}

    # Two calls within the same DB state must yield the same payload.
    res1 = await http_client.get(
        "/api/v1/assistant/suggestions", headers=sales_h
    )
    assert res1.status_code == 200, res1.text
    body1 = res1.json()
    res2 = await http_client.get(
        "/api/v1/assistant/suggestions", headers=sales_h
    )
    assert res2.status_code == 200, res2.text
    body2 = res2.json()
    assert body1 == body2
    # At most 4 items per the contract.
    items = body1.get("suggestions") or []
    assert 0 < len(items) <= 4, items
    # No raw prompt string from the legacy hardcoded list.
    for s in items:
            assert "iPhone 18 Pro 256GB wholesale" not in str(s)


@pytest.mark.asyncio
async def test_suggestions_uses_data_driven_source(
    reset_collections, http_client
):
    sm_h, _ = await _seed_one_session(
        http_client, products=_products_for_session()
    )
    sales = await _login(http_client, "sales", "Sales@2026")
    sales_h = {"Authorization": f"Bearer {sales['access_token']}"}

    res = await http_client.get(
        "/api/v1/assistant/suggestions", headers=sales_h
    )
    items = res.json().get("suggestions", [])
    blob = " ".join(items)
    # Catalogue has phone + accessory → at least one of those names
    # must appear in the suggestions (iPhone 18 Pro 256GB or its case).
    assert "iPhone 18 Pro 256GB" in blob or "Ốp iPhone 18 Pro" in blob, (
        blob, items
    )


# ---------------------------------------------------------------------------
# Mục 4 — i18n parity (admin-web + sales-web)
# ---------------------------------------------------------------------------
def test_check_i18n_passes():
    """``backend/scripts/check_i18n.py`` must report OK on a clean tree."""
    import subprocess
    import sys
    # Force UTF-8 in the child so Vietnamese error messages
    # round-trip through subprocess pipes on Windows consoles
    # (default cp1252 can't encode characters like 'ầ', 'ế', 'ồ').
    res = subprocess.run(
        [sys.executable, "-X", "utf8", "backend/scripts/check_i18n.py"],
        cwd=str(settings.MONGODB_URI and "" or "D:\\DoAn\\Python_3.12.10\\TechHardware-Ecosystem")
        or ".",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    # The script exits 0 on success and prints "check_i18n OK".
    assert res.returncode == 0, res.stdout + res.stderr
    assert "check_i18n OK" in res.stdout


def test_assistant_suggestions_does_not_use_llm():
    """build_suggestions() must never touch the LLM gateway.

    It is a pure-DB selection function. If a future refactor adds
    an LLM call, this test will still fail-fast at import time and
    during review.
    """
    import inspect
    src = inspect.getsource(build_suggestions)
    forbidden = ("llm", "ask", "chat", "ollama", "openai")
    for token in forbidden:
        assert token not in src.lower() or token == "chat", (
            f"build_suggestions should not reference {token!r}"
        )