"""Tests for /api/v1/sales-tools/quote/* (T43-S0).

Lookup was removed in T43-S0 §1; only the quote flow remains on the
``sales-tools`` router. These tests cover the deterministic body
assembly in ``services.quote_content`` plus the two endpoints
``/quote/compute`` and ``/quote/answer``.
"""
from __future__ import annotations

import os
import sys
from typing import Any, Dict

import httpx
import pytest

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from app.main import app  # noqa: E402
from core.database import connect_to_mongo, close_mongo_connection  # noqa: E402
from services.quote_content import (  # noqa: E402
    QuoteFigures,
    compose_quote_body,
    validate_full_text,
)


@pytest.fixture(autouse=True)
async def _lifespan():
    await connect_to_mongo()
    yield
    await close_mongo_connection()


# ---------------------------------------------------------------------------
# Pure-Python tests for the deterministic body (no HTTP, no DB).
# ---------------------------------------------------------------------------


def test_quote_body_required_numbers_present_and_validator_clean():
    """Master scenario: 30.000.000 / 27.300.000 / 819.000.000 / 9% / BH 12."""
    body = compose_quote_body(
        unit_price_before_discount=30_000_000,
        discount_percent=9,
        unit_price_after_discount=27_300_000,
        qty=30,
        total_price=819_000_000,
        selected_tier={"min_qty": 20, "max_qty": 49, "percent": 9},
        discount_policy_title="Chinh sach si Q4",
        warranty_months=12,
    )
    # Every required figure must appear.
    for needle in ("30.000.000đ", "27.300.000đ", "819.000.000đ", "9%", "12 tháng"):
        assert needle in body, f"missing {needle!r} in body:\n{body}"
    # Post-validator reports zero warnings on the deterministic body.
    warnings = validate_full_text(
        body,
        figures=QuoteFigures(
            unit_price_before_discount=30_000_000,
            discount_percent=9,
            unit_price_after_discount=27_300_000,
            total_price=819_000_000,
        ),
    )
    assert warnings == [], warnings


def test_quote_body_validator_catches_missing_number():
    """Removing a number from the body must be flagged by the validator."""
    body = compose_quote_body(
        unit_price_before_discount=30_000_000,
        discount_percent=9,
        unit_price_after_discount=27_300_000,
        qty=30,
        total_price=819_000_000,
        selected_tier={"min_qty": 20, "max_qty": 49, "percent": 9},
        discount_policy_title=None,
        warranty_months=None,
    )
    # Strip the total — the validator must complain.
    tampered = body.replace("819.000.000đ", "")
    warnings = validate_full_text(
        tampered,
        figures=QuoteFigures(
            unit_price_before_discount=30_000_000,
            discount_percent=9,
            unit_price_after_discount=27_300_000,
            total_price=819_000_000,
        ),
    )
    assert any("missing_number:819.000.000đ" in w for w in warnings), warnings


# ---------------------------------------------------------------------------
# HTTP integration tests for /sales-tools/quote/compute + /quote/answer.
# ---------------------------------------------------------------------------


async def _login(client: httpx.AsyncClient, username: str, password: str) -> Dict[str, Any]:
    res = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert res.status_code == 200, f"login failed for {username}: {res.text}"
    body = res.json()
    assert body["token_type"] == "bearer"
    return body


async def _token(username: str, password: str) -> str:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        body = await _login(client, username, password)
        return body["access_token"]


def _bearer(token: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_quote_unauthenticated_returns_401():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post(
            "/api/v1/sales-tools/quote/compute",
            json={"query": "iPhone 18 Pro 256GB", "qty": 30},
        )
    assert res.status_code == 401, res.text


@pytest.mark.asyncio
async def test_quote_standard_scenario_30_units_returns_9pct_and_819m():
    token = await _token("sales", "Sales@2026")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post(
            "/api/v1/sales-tools/quote/compute",
            json={"query": "iPhone 18 Pro 256GB", "qty": 30},
            headers=_bearer(token),
        )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["qty"] == 30
    assert body["discount_percent"] == 9.0
    assert body["unit_price_before_discount"] == 30_000_000.0
    assert body["unit_price_after_discount"] == 27_300_000.0
    assert body["total_price"] == 819_000_000.0


@pytest.mark.asyncio
async def test_quote_ai_answer_returns_full_text_with_required_figures():
    """End-to-end: compute + answer must produce a draft that the
    validator considers complete (warnings == []), and the body must
    carry the four canonical numbers."""
    token = await _token("sales", "Sales@2026")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1) compute
        res_compute = await client.post(
            "/api/v1/sales-tools/quote/compute",
            json={"query": "iPhone 18 Pro 256GB", "qty": 30},
            headers=_bearer(token),
        )
    assert res_compute.status_code == 200, res_compute.text
    fig = res_compute.json()
    headers = _bearer(token)

    warranty = fig["product"]["warranty_months"]
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res_answer = await client.post(
            "/api/v1/sales-tools/quote/answer",
            json={
                "query": "Báo giá sỉ cho khách doanh nghiệp",
                "qty": fig["qty"],
                "unit_price_before_discount": fig["unit_price_before_discount"],
                "discount_percent": fig["discount_percent"],
                "unit_price_after_discount": fig["unit_price_after_discount"],
                "total_price": fig["total_price"],
                "selected_tier": fig["selected_tier"],
                "discount_policy_title": fig["discount_policy_title"],
                "warranty_months": warranty,
            },
            headers=headers,
        )
    assert res_answer.status_code == 200, res_answer.text
    payload = res_answer.json()
    text = payload["content"]
    for needle in ("30.000.000đ", "27.300.000đ", "819.000.000đ", "9%"):
        assert needle in text, f"missing {needle!r} in answer text:\n{text}"
    # Warranty is only required if the seeded product carries one.
    if warranty:
        assert f"{warranty} tháng" in text, f"missing warranty in text:\n{text}"
    # Validator warnings MUST be empty for the standard scenario.
    missing = [w for w in payload["warnings"] if w.startswith("validator:")]
    assert missing == [], f"validator complained: {missing}"


@pytest.mark.asyncio
async def test_quote_content_consult_refuses_empty_figures_payload():
    """422 when any of the five required figures is missing — keeps the
    Sales Portal honest: AI never writes numbers for quote_email."""
    token = await _token("sales", "Sales@2026")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post(
            "/api/v1/content/consult",
            json={
                "content_type": "quote_email",
                "source_query": "Báo giá sỉ cho khách doanh nghiệp",
                # Intentionally omitting the quote_* Rule Engine figures
                # — the server MUST refuse with 422.
            },
            headers=_bearer(token),
        )
    assert res.status_code == 422, res.text
    body = res.json()
    detail = body.get("error", {}).get("detail") or {}
    assert detail.get("reason") == "quote_email_requires_rule_engine_figures", body
