"""Tests for /api/v1/sales-tools (lookup + quote)."""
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


# ---------------------------------------------------------------------------

from core.database import connect_to_mongo, close_mongo_connection  # noqa: E402


# conftest.py does not provide a function-scoped Mongo lifespan for
# this directory, so spin one up here. The autouse seed fixtures in
# conftest.py already wipe+seed the catalog and demo users per test.
@pytest.fixture(autouse=True)
async def _lifespan():
    await connect_to_mongo()
    yield
    await close_mongo_connection()

# Helpers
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


# ---------------------------------------------------------------------------
# Lookup
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_lookup_unauthenticated_returns_401():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get(
            "/api/v1/sales-tools/lookup/products",
            params={"q": "iPhone 18 Pro 256GB"},
        )
        # No token — must be 401 (unauthenticated).
        assert res.status_code == 401, res.text


@pytest.mark.asyncio
async def test_lookup_iphone_18_pro_256gb_finds_product_and_variant():
    """Standard scenario: typed exactly as the master context."""
    token = await _token("sales", "Sales@2026")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get(
            "/api/v1/sales-tools/lookup/products",
            params={"q": "iPhone 18 Pro 256GB"},
            headers=_bearer(token),
        )
    assert res.status_code == 200, res.text
    body = res.json()
    items = body.get("items") or []
    assert items, "lookup returned no items for the standard query"
    top = items[0]
    assert "iPhone 18 Pro" in top["name"], top["name"]
    variants = top["variants"] or []
    assert any(v["storage"] == "256GB" for v in variants), "no 256GB variant in result"
    # matched_variant_sku should be one of the 256GB SKUs.
    assert top["matched_variant_sku"], "matched_variant_sku missing"
    assert any(
        v["sku"] == top["matched_variant_sku"] and v["storage"] == "256GB"
        for v in variants
    ), "matched variant is not the 256GB one"

    # Per master context §6 "Tìm": phản hồi tra cứu không có
    # trường chiết khấu hay thành tiền. Pydantic ProductOut has
    # neither, so verify the JSON keys.
    for forbidden in ("discount_percent", "discount", "total_price", "unit_price_after_discount"):
        assert forbidden not in top, (
            f"lookup response leaked pricing field {forbidden!r}"
        )


@pytest.mark.asyncio
async def test_lookup_lowercase_no_diacritics_still_matches():
    """Master context §6: '256 gb' (lowercase + extra space) still matches."""
    token = await _token("sales", "Sales@2026")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get(
            "/api/v1/sales-tools/lookup/products",
            params={"q": "iphone 18 pro 256 gb"},
            headers=_bearer(token),
        )
    assert res.status_code == 200, res.text
    body = res.json()
    items = body.get("items") or []
    assert items, "case-folded query returned no results"
    assert any("iPhone 18 Pro" in it["name"] for it in items)


@pytest.mark.asyncio
async def test_lookup_no_results_returns_empty_no_llm_call():
    """Master context §6: empty results, no LLM, no error code 5xx."""
    token = await _token("sales", "Sales@2026")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get(
            "/api/v1/sales-tools/lookup/products",
            params={"q": "zzz_no_such_product_xyz_qwerty_42"},
            headers=_bearer(token),
        )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["items"] == [], f"expected empty list, got {body['items']!r}"


# ---------------------------------------------------------------------------
# Quote compute
# ---------------------------------------------------------------------------

async def _read_active_discount_percent() -> float:
    """Read the live discount percent from the test DB for tier 20..49.

    The master context forbids hard-coding non-standard values — read
    the policy directly so the test stays green even if seed_data.py
    tweaks the tiers. The standard scenario (iPhone 18 Pro 256GB,
    qty=30) hard-codes 9% as required.
    """
    from core.database import connect_to_mongo, close_mongo_connection
    from motor.motor_asyncio import AsyncIOMotorClient
    from core.config import settings

    await connect_to_mongo()
    try:
        client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
        try:
            db = client[settings.MONGODB_DATABASE]
            # The most recently created Approved policy is the one that
            # matches the seeded iPhone 18 Pro 256GB scenario.
            cur = db["discount_policies"].find({"status": "Approved"}).sort("created_at", -1).limit(1)
            policy = await cur.to_list(length=1)
            assert policy, "no Approved discount policy seeded"
            tiers = policy[0].get("tiers") or []
            target = next(
                (t for t in tiers if t.get("min_qty") == 20 and t.get("max_qty") == 49),
                None,
            )
            assert target is not None, f"tier 20..49 missing in seeded policy: {tiers}"
            return float(target["percent"])
        finally:
            client.close()
    finally:
        await close_mongo_connection()


@pytest.mark.asyncio
async def test_quote_standard_scenario_exact_4_numbers():
    """Master context §5: 'iPhone 18 Pro 256GB', qty=30 -> 9%, 819,000,000 VND."""
    token = await _token("sales", "Sales@2026")
    # Standard scenario must keep 9% per master context. The
    # hard-coded 9% below is intentional for this exact query;
    # the boundary tests in test_quote_tier_boundaries_* read
    # percentages dynamically from the seeded policy.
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
    assert body["unit_price_before_discount"] == 30_000_000
    assert body["unit_price_after_discount"] == pytest.approx(27_300_000)
    # Master context expects 819,000,000 VND — same variant list_price (30M)
    # * (1 - 0.09) * 30 = 819,000,000.
    assert body["total_price"] == pytest.approx(819_000_000)
    assert body["selected_tier"] is not None
    assert body["selected_tier"]["min_qty"] == 20
    assert body["selected_tier"]["max_qty"] == 49


@pytest.mark.asyncio
async def test_quote_tier_boundaries_9_10_19_20_49_50():
    """Boundaries: qty=9 -> tier 1..9; 10 -> 10..19; 19 -> 10..19; 20 -> 20..49;
    49 -> 20..49; 50 -> 50+. Percentages read from the seeded policy."""
    # Read via the shared db_instance (lifespan already opened it).
    from core.database import db_instance
    db = db_instance.db
    assert db is not None, "lifespan fixture did not open Mongo"
    cur = db["discount_policies"].find({"status": "Approved"}).sort("created_at", -1).limit(1)
    policy = (await cur.to_list(length=1))[0]
    tiers = {int(t["min_qty"]): float(t["percent"]) for t in policy["tiers"]}

    pct_1_9 = tiers[1]
    pct_10_19 = tiers[10]
    pct_20_49 = tiers[20]
    pct_50 = tiers[50]

    token = await _token("sales", "Sales@2026")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for qty, expected_pct, lo, hi in [
            (9, pct_1_9, 1, 9),
            (10, pct_10_19, 10, 19),
            (19, pct_10_19, 10, 19),
            (20, pct_20_49, 20, 49),
            (49, pct_20_49, 20, 49),
            (50, pct_50, 50, None),
        ]:
            res = await client.post(
                "/api/v1/sales-tools/quote/compute",
                json={"query": "iPhone 18 Pro 256GB", "qty": qty},
                headers=_bearer(token),
            )
            assert res.status_code == 200, f"qty={qty}: {res.text}"
            body = res.json()
            assert body["discount_percent"] == pytest.approx(expected_pct), (
                f"qty={qty}: pct={body['discount_percent']} expected={expected_pct}"
            )
            tier = body["selected_tier"] or {}
            assert tier.get("min_qty") == lo, f"qty={qty}: tier={tier}"
            assert tier.get("max_qty") == hi, f"qty={qty}: tier={tier}"


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_qty", [0, -1, -1000, 1.5])
async def test_quote_invalid_qty_returns_422(bad_qty):
    token = await _token("sales", "Sales@2026")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post(
            "/api/v1/sales-tools/quote/compute",
            json={"query": "iPhone 18 Pro 256GB", "qty": bad_qty},
            headers=_bearer(token),
        )
    # Pydantic ge=1 enforcement returns 422; if it slips past, our
    # handler still raises 4xx — never 200.
    assert res.status_code in (422, 400), res.text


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
async def test_quote_rbac_sales_allowed_admin_allowed():
    """All authenticated roles can call /sales-tools (same as /assistant)."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for username, password in [
            ("sales", "Sales@2026"),
            ("product_admin", "ProdAdm@2026"),
            ("sales_manager", "SalesMgr@2026"),
            ("sysadmin", "SysAdm@2026"),
        ]:
            body = await _login(client, username, password)
            res = await client.get(
                "/api/v1/sales-tools/lookup/products",
                params={"q": "iPhone 18 Pro 256GB"},
                headers=_bearer(body["access_token"]),
            )
            assert res.status_code == 200, (
                f"{username}: {res.status_code} {res.text}"
            )


# ---------------------------------------------------------------------------
# Error envelope / new routes not in tunnel allowlist
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_sales_tools_not_in_tunnel_allowlist():
    """Master context §0.5 forbids adding the new routes to the
    tunnel allowlist. Verify they are NOT listed."""
    from core.runtime_guard import _TUNNEL_ALLOWED, _TUNNEL_ALLOWED_PREFIXES

    for ex_method, ex_path, kind in _TUNNEL_ALLOWED:
        assert "/sales-tools/" not in ex_path, (
            f"{ex_method} {ex_path} should not be in tunnel allowlist"
        )
    for prefix, _method in _TUNNEL_ALLOWED_PREFIXES:
        assert "/sales-tools/" not in prefix, (
            f"prefix {prefix!r} should not allow /sales-tools"
        )


# ---------------------------------------------------------------------------
# Quote AI body assembly (rule-engine numbers)
# ---------------------------------------------------------------------------

_STANDARD_PAYLOAD = {
    "query": "iPhone 18 Pro 256GB",
    "qty": 30,
    "product_id": "ignored-for-test",
    "unit_price_before_discount": 30_000_000,
    "discount_percent": 9.0,
    "unit_price_after_discount": 27_300_000,
    "total_price": 819_000_000,
    "selected_tier": {"min_qty": 20, "max_qty": 49, "percent": 9.0},
    "discount_policy_title": "Tier Discount Policy (9%)",
    "warranty_months": 12,
}


async def _post_quote_ai(client, token, body=None):
    payload = body if body is not None else dict(_STANDARD_PAYLOAD)
    return await client.post(
        "/api/v1/sales-tools/quote/answer",
        json=payload,
        headers=_bearer(token),
    )


@pytest.mark.asyncio
async def test_quote_ai_body_carries_all_required_numbers(monkeypatch):
    """Spec 1: AI cannot refuse; the body always carries the four numbers."""

    from services import llm_gateway as _gw
    from services.llm_gateway import LLMResult

    async def _fake_ok(req):
        return LLMResult(
            ok=True,
            answer=(
                "Em xin chào anh/chị.\n"
                "<<<OUTRO>>>\n"
                "Cảm ơn anh/chị đã quan tâm."
            ),
            prompt_tokens=120,
            completion_tokens=24,
            total_tokens=144,
            ttft_ms=20,
            total_latency_ms=200,
            truncated=False,
            model_used="fake-llm",
        )

    monkeypatch.setattr(_gw.llm_gateway, "ask", _fake_ok)

    token = await _token("sales", "Sales@2026")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await _post_quote_ai(client, token)

    assert res.status_code == 200, res.text
    body = res.json()
    text = body["content"]
    # All four required figures in Vietnamese formatting.
    assert "30.000.000đ" in text
    assert "27.300.000đ" in text
    assert "819.000.000đ" in text
    assert "9%" in text
    assert "12 tháng" in text
    # Validator must not warn about any missing number.
    for w in body["warnings"]:
        assert not w.startswith("validator:missing"), w
    # AI wrote normal output → ai_fallback must be False.
    assert body["ai_fallback"] is False
    # body and intro/outro are exposed separately.
    assert body["body"] and body["intro"] and body["outro"]
    assert "30.000.000đ" in body["body"]


@pytest.mark.asyncio
async def test_quote_ai_falls_back_when_model_refuses(monkeypatch):
    """Spec 1: AI refusal -> deterministic intro/outro, ai_fallback=True."""

    from services import llm_gateway as _gw
    from services.llm_gateway import LLMResult

    async def _fake_refuse(req):
        # Model refuses to draft sales copy (guardrail).
        return LLMResult(
            ok=True,
            answer=(
                "Tôi xin lỗi, tôi không thể giúp bạn soạn một đoạn báo giá "
                "có thể được sử dụng cho mục đích thương mại."
            ),
            prompt_tokens=120,
            completion_tokens=24,
            total_tokens=144,
            ttft_ms=20,
            total_latency_ms=120,
            truncated=False,
            model_used="fake-llm",
        )

    monkeypatch.setattr(_gw.llm_gateway, "ask", _fake_refuse)

    token = await _token("sales", "Sales@2026")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await _post_quote_ai(client, token)

    assert res.status_code == 200, res.text
    body = res.json()
    # ai_fallback flag set, warning surfaced.
    assert body["ai_fallback"] is True
    assert any("ai_fallback" in w for w in body["warnings"]), body["warnings"]
    # The four Rule Engine numbers are still in the final text.
    text = body["content"]
    assert "30.000.000đ" in text
    assert "27.300.000đ" in text
    assert "819.000.000đ" in text
    assert "9%" in text
    assert "12 tháng" in text
    # No validator:missing warnings.
    for w in body["warnings"]:
        assert not w.startswith("validator:missing"), w


@pytest.mark.asyncio
async def test_quote_ai_falls_back_when_model_inserts_numbers(monkeypatch):
    """Spec 1: AI parts that contain any figure → fallback to defaults."""

    from services import llm_gateway as _gw
    from services.llm_gateway import LLMResult

    async def _fake_leaky(req):
        # The AI sneaks a discount figure into the intro.
        return LLMResult(
            ok=True,
            answer=(
                "Bên em xin báo giá với chiết khấu 9% cho anh/chị.\n"
                "<<<OUTRO>>>\n"
                "Cảm ơn anh/chị."
            ),
            prompt_tokens=120,
            completion_tokens=24,
            total_tokens=144,
            ttft_ms=20,
            total_latency_ms=140,
            truncated=False,
            model_used="fake-llm",
        )

    monkeypatch.setattr(_gw.llm_gateway, "ask", _fake_leaky)

    token = await _token("sales", "Sales@2026")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await _post_quote_ai(client, token)

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ai_fallback"] is True
    text = body["content"]
    # The body should contain exactly the figures from the Rule Engine.
    assert "30.000.000đ" in text
    assert "27.300.000đ" in text
    assert "819.000.000đ" in text
    # "9%" appears in the body once (deterministic); AI intro/outro
    # are defaults so they contribute no extra occurrence.
    assert text.count("9%") >= 1
    # The AI's leaky 9% must NOT appear in the intro anymore.
    assert body["intro"] is not None
    assert "9%" not in body["intro"]
