"""Tests for the policy-importer specs in MASTER_CONTEXT_admin_portal_v2 §P.

Covers:
- Word and PDF parsers honour the per-tier layout (one tier per row)
  just like Excel / CSV.
- Downloadable templates (Excel + Word) round-trip: filling 2
  example rows yields 0 row-level errors.
- Sales users receive 403 on /ingestion/policy/commit and on every
  PriceList / DiscountPolicy creation endpoint.
- Friendly error messages — the raw Python "could not convert
  string to float" string never leaks out to the API response.
"""

from __future__ import annotations

import io
import os
import tempfile
from typing import Any, Dict

import pytest
import httpx
import pytest
import pytest_asyncio

from app.main import app


@pytest_asyncio.fixture
async def _lifespan():
    from core.database import close_mongo_connection, connect_to_mongo

    await connect_to_mongo()
    yield
    await close_mongo_connection()


@pytest_asyncio.fixture
async def client(_lifespan):
    """Yield an httpx AsyncClient wired to the FastAPI app."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as ac:
        yield ac


async def _login(client, *, username: str, password: str) -> str:
    r = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth_headers(token: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Per-tier mode (Word + PDF)
# ---------------------------------------------------------------------------


def _write_docx(rows: list[list[str]]) -> str:
    from docx import Document

    doc = Document()
    table = doc.add_table(rows=1, cols=len(rows[0]))
    table.style = "Table Grid"
    for c, name in enumerate(rows[0]):
        table.rows[0].cells[c].text = name
    for r in rows[1:]:
        row = table.add_row()
        for c, val in enumerate(r):
            row.cells[c].text = val
    f = tempfile.NamedTemporaryFile(suffix=".docx", delete=False)
    doc.save(f.name)
    f.close()
    return f.name


def _write_pdf(rows: list[list[str]]) -> str:
    """Build a tiny text-only PDF via pdfplumber's own save is non-trivial.

    Use pdfplumber to inspect what comes back; if the env has no PDF
    writer, skip with an explanatory note. Otherwise emit a simple
    table-shaped text PDF using ``fpdf2`` if available.
    """
    try:
        from fpdf import FPDF  # type: ignore
    except Exception:
        pytest.skip("fpdf2 not installed — skipping PDF parse test")
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=10)
    col_w = pdf.get_page_width() / max(1, len(rows[0]))
    for r in rows:
        for c, val in enumerate(r):
            pdf.cell(col_w, 8, str(val)[:30], border=1)
        pdf.ln(8)
    f = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    pdf.output(f.name)
    f.close()
    return f.name


def test_word_per_tier_layout_groups_rows():
    """One discount policy, two tier rows in a single Word table."""
    from services.ingestion.policy_importer import (
        parse_policy_word_rows,
        DiscountPolicyRow,
    )

    rows = [
        ["title", "product_id", "category_id", "tier_min_qty",
         "tier_max_qty", "tier_percent", "effective_from", "effective_to"],
        ["WP1", "p1", "", "1", "9", "0", "01/01/2026", "31/12/2026"],
        ["WP1", "p1", "", "10", "19", "5", "01/01/2026", "31/12/2026"],
    ]
    path = _write_docx(rows)
    try:
        result = parse_policy_word_rows(path, kind="discount_policy")
    finally:
        os.unlink(path)
    assert result.is_clean, [e.to_dict() for e in result.row_errors]
    assert len(result.rows) == 1
    policy: DiscountPolicyRow = result.rows[0]
    assert policy.title == "WP1"
    assert len(policy.tiers) == 2
    assert policy.tiers[0]["min_qty"] == 1 and policy.tiers[0]["max_qty"] == 9
    assert policy.tiers[1]["min_qty"] == 10 and policy.tiers[1]["max_qty"] == 19


def test_pdf_per_tier_layout_groups_rows():
    """Same per-tier layout, fed via PDF extraction."""
    from services.ingestion.policy_importer import (
        parse_policy_pdf_rows,
        DiscountPolicyRow,
    )

    rows = [
        ["title", "product_id", "category_id", "tier_min_qty",
         "tier_max_qty", "tier_percent", "effective_from", "effective_to"],
        ["PP1", "p1", "", "1", "9", "0", "01/01/2026", "31/12/2026"],
        ["PP1", "p1", "", "10", "19", "5", "01/01/2026", "31/12/2026"],
    ]
    path = _write_pdf(rows)
    try:
        result = parse_policy_pdf_rows(path, kind="discount_policy")
    finally:
        os.unlink(path)
    assert result.is_clean, [e.to_dict() for e in result.row_errors]
    assert len(result.rows) == 1
    policy: DiscountPolicyRow = result.rows[0]
    assert policy.title == "PP1"
    assert len(policy.tiers) == 2


def test_price_list_template_excel_roundtrip_zero_errors():
    """Template ships with 2 example rows; parser should accept them with 0 errors."""
    from services.ingestion.policy_importer import (
        build_price_list_template_excel,
        parse_policy_file,
    )

    data = build_price_list_template_excel()
    f = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
    f.write(data)
    f.close()
    try:
        result = parse_policy_file(f.name, kind="price_list")
    finally:
        os.unlink(f.name)
    assert result.is_clean, [e.to_dict() for e in result.row_errors]
    assert result.row_count == 2


def test_discount_template_excel_roundtrip_zero_errors():
    """Per-tier discount template ships with 2 tiers of 1 policy → 1 grouped row."""
    from services.ingestion.policy_importer import (
        build_discount_template_excel,
        parse_policy_file,
    )

    data = build_discount_template_excel()
    f = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
    f.write(data)
    f.close()
    try:
        result = parse_policy_file(f.name, kind="discount_policy")
    finally:
        os.unlink(f.name)
    assert result.is_clean, [e.to_dict() for e in result.row_errors]
    assert result.row_count == 1


def test_price_list_template_docx_roundtrip_zero_errors():
    from services.ingestion.policy_importer import (
        build_price_list_template_docx,
        parse_policy_word_rows,
    )

    data = build_price_list_template_docx()
    f = tempfile.NamedTemporaryFile(suffix=".docx", delete=False)
    f.write(data)
    f.close()
    try:
        result = parse_policy_word_rows(f.name, kind="price_list")
    finally:
        os.unlink(f.name)
    assert result.is_clean, [e.to_dict() for e in result.row_errors]


def test_discount_template_docx_roundtrip_zero_errors():
    from services.ingestion.policy_importer import (
        build_discount_template_docx,
        parse_policy_word_rows,
    )

    data = build_discount_template_docx()
    f = tempfile.NamedTemporaryFile(suffix=".docx", delete=False)
    f.write(data)
    f.close()
    try:
        result = parse_policy_word_rows(f.name, kind="discount_policy")
    finally:
        os.unlink(f.name)
    assert result.is_clean, [e.to_dict() for e in result.row_errors]
    assert len(result.rows) == 1


def test_price_friendly_error_message_no_python_leak():
    """Garbage in list_price must surface a human message, not Python's
    ``could not convert string to float`` raw traceback.
    """
    from services.ingestion.policy_importer import _coerce_price

    with pytest.raises(ValueError) as exc_info:
        _coerce_price("not-a-number")
    msg = str(exc_info.value)
    assert "could not convert string to float" not in msg
    assert "list_price" in msg


# ---------------------------------------------------------------------------
# RBAC — sales cannot reach the write routes.
# ---------------------------------------------------------------------------


def _client():
    # Provided by the client fixture above.
    raise NotImplementedError("use the client fixture instead")


@pytest.mark.asyncio
async def test_sales_cannot_commit_policy_import(client):
    token = await _login(client, username="sales", password="Sales@2026")
    r = await client.post(
        "/api/v1/ingestion/policy/commit",
        headers=_auth_headers(token),
        json={
            "kind": "price_list",
            "rows": [{
                "title": "x", "product_id": "y",
                "list_price": 1.0,
                "effective_from": "2026-01-01",
            }],
        },
    )
    assert r.status_code == 403, r.text


@pytest.mark.asyncio
async def test_sales_cannot_create_price_list(client):
    token = await _login(client, username="sales", password="Sales@2026")
    r = await client.post(
        "/api/v1/policies/price-lists",
        headers=_auth_headers(token),
        json={
            "title": "x", "product_id": "y", "list_price": 1.0,
            "effective_from": "2026-01-01",
        },
    )
    assert r.status_code == 403, r.text


@pytest.mark.asyncio
async def test_sales_cannot_create_discount_policy(client):
    token = await _login(client, username="sales", password="Sales@2026")
    r = await client.post(
        "/api/v1/policies/discount-policies",
        headers=_auth_headers(token),
        json={
            "title": "x",
            "product_ids": ["y"],
            "tiers": [{"min_qty": 1, "max_qty": 9, "percent": 0}],
            "effective_from": "2026-01-01",
        },
    )
    assert r.status_code == 403, r.text