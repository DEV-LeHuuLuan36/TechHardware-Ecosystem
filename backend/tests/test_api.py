import pytest
import httpx
import os
import sys

# Ensure backend root is on sys.path
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from app.main import app
from core.database import connect_to_mongo, close_mongo_connection

@pytest.fixture(autouse=True)
async def lifespan_fixture():
    await connect_to_mongo()
    yield
    await close_mongo_connection()

@pytest.mark.asyncio
async def test_health_endpoint():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/health")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "healthy"
        assert "database" in data

@pytest.mark.asyncio
async def test_admin_login():
    """T1.1: legacy admin/admin123 is gone. Login with the new SYSTEM_ADMIN."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post("/api/v1/auth/login", json={
            "username": "sysadmin",
            "password": "SysAdm@2026"
        })
        assert res.status_code == 200, res.text
        data = res.json()
        assert "access_token" in data
        assert data["token_type"] == "bearer"
        assert data["user"]["role"] == "SYSTEM_ADMIN"
        # T1.1: full user payload includes id, email, full_name.
        for field in ("id", "username", "email", "full_name", "role", "is_active"):
            assert field in data["user"], f"missing field {field} in user payload"

@pytest.mark.asyncio
async def test_list_products_and_categories():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Categories
        cat_res = await client.get("/api/v1/categories/")
        assert cat_res.status_code == 200
        categories = cat_res.json()
        assert len(categories) >= 10

        # Products
        prod_res = await client.get("/api/v1/products/")
        assert prod_res.status_code == 200
        data = prod_res.json()
        assert "items" in data
        assert len(data["items"]) >= 10

@pytest.mark.asyncio
async def test_compatibility_checker():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        prod_res = await client.get("/api/v1/products/")
        items = prod_res.json()["items"]
        
        cpu = next((p for p in items if p["brand"] == "Intel"), None)
        mb = next((p for p in items if p["brand"] == "ASUS" and "Z790" in p["name"]), None)
        
        if cpu and mb:
            res = await client.post("/api/v1/compatibility/check", json={
                "items": [
                    {"category": "cpu", "product_id": cpu["id"]},
                    {"category": "motherboard", "product_id": mb["id"]}
                ]
            })
            assert res.status_code == 200
            data = res.json()
            assert "is_compatible" in data
            assert data["is_compatible"] is True

@pytest.mark.asyncio
async def test_ai_copilot_chat():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=60.0) as client:
        res = await client.post("/api/v1/ai/chat", json={
            "message": "Ryzen 7 7800X3D dùng với RAM DDR4 được không?",
            "mode": "qa"
        })
        assert res.status_code == 200
        data = res.json()
        assert "reply" in data
        assert len(data["reply"]) > 10
        assert "recommended_products" in data

@pytest.mark.asyncio
async def test_ai_customer_reply():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=60.0) as client:
        res = await client.post("/api/v1/ai/generate-customer-reply", json={
            "customer_query": "Tư vấn cho tôi cấu hình PC dùng Ryzen 7 7800X3D và RTX 4080 Super",
            "tone": "professional"
        })
        assert res.status_code == 200
        data = res.json()
        assert "reply" in data
        assert len(data["reply"]) > 20

@pytest.mark.asyncio
async def test_ai_sales_script():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=60.0) as client:
        res = await client.post("/api/v1/ai/generate-sales-script", json={
            "scenario": "Khách muốn dùng nguồn cũ 550W cho card RTX 4080 Super",
            "target_customer": "Gamer"
        })
        assert res.status_code == 200
        data = res.json()
        assert "reply" in data
        assert len(data["reply"]) > 20

@pytest.mark.asyncio
async def test_ai_marketing_content():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=60.0) as client:
        res = await client.post("/api/v1/ai/generate-marketing-content", json={
            "product_or_topic": "Bộ đôi Ryzen 7 7800X3D & RTX 4080 Super",
            "channel": "Fanpage Facebook",
            "tone": "hấp dẫn chuyên nghiệp"
        })
        assert res.status_code == 200
        data = res.json()
        assert "reply" in data
        assert len(data["reply"]) > 20

@pytest.mark.asyncio
async def test_ai_config():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/ai/config")
        assert res.status_code == 200
        data = res.json()
        assert data["ollama_model"] == "llama3.1:8b"
        assert data["ollama_num_ctx"] == 16384
        assert data["active_provider"] == "Ollama (llama3.1:8b)"
        assert "openai" not in str(data).lower()

@pytest.mark.asyncio
async def test_ai_grounded_fallback_when_ollama_offline(monkeypatch):
    from services.ai import ai_service
    # Simulate Ollama offline by redirecting to unreachable port.
    # monkeypatch.setattr auto-restores after the test, so no state
    # leaks to subsequent tests even if this test aborts.
    monkeypatch.setattr(
        ai_service.ollama_provider, "base_url", "http://127.0.0.1:54321"
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=15.0) as client:
        res = await client.post("/api/v1/ai/chat", json={
            "message": "Ryzen 7 7800X3D dùng với RAM DDR4 được không?",
            "mode": "qa"
        })
        assert res.status_code == 200
        data = res.json()
        assert data["model_used"] == "Hardware Advisory Grounded Engine"
        assert "KHÔNG TƯƠNG THÍCH VỚI RAM DDR4" in data["reply"]

@pytest.mark.asyncio
async def test_ai_cache_invalidation():
    from services.ai import ai_service
    # Seed cache
    await ai_service.build_knowledge_context()
    assert ai_service._cached_context is not None
    # Invalidate cache
    ai_service.refresh_context()
    assert ai_service._cached_context is None

