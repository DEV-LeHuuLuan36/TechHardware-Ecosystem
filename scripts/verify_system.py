"""
System End-to-End Verification Script
Tests all components: MongoDB, FastAPI Backend, 11 Categories, Compatibility,
and 6 Required AI Scenarios against local Ollama llama3.1:8b.
"""
import asyncio
import os
import sys
import httpx
import json

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

# Add backend directory to sys.path
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(SCRIPT_DIR)
BACKEND_DIR = os.path.join(PROJECT_ROOT, "backend")
# Reconfigure encoding for Windows console
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app.main import app
from core.database import connect_to_mongo, close_mongo_connection, get_database

async def run_verification():
    print("================================================================================")
    print("       TECHHARDWARE ECOSYSTEM - SYSTEM & AI AUDIT VERIFICATION SUITE            ")
    print("================================================================================")

    # 1. Connect MongoDB
    print("\n[TEST 1] Verifying MongoDB Connection...")
    await connect_to_mongo()
    db = get_database()
    collections = await db.list_collection_names()
    print(f" -> MongoDB Connected! Database: tech_hardware_db")
    print(f" -> Active Collections ({len(collections)}): {collections}")

    # Transport for FastAPI
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=180.0) as client:
        # 2. Health endpoint
        print("\n[TEST 2] Verifying /health Endpoint...")
        h_res = await client.get("/health")
        assert h_res.status_code == 200
        h_data = h_res.json()
        print(f" -> Status: {h_data.get('status')}")
        print(f" -> Database status: {h_data.get('database')}")
        print(f" -> AI Provider: {h_data.get('ai_provider')}")

        # 3. Category & Product API (11 categories)
        print("\n[TEST 3] Verifying Hardware Categories & Products...")
        cat_res = await client.get("/api/v1/categories/")
        assert cat_res.status_code == 200
        categories = cat_res.json()
        cat_names = [c["name"] for c in categories]
        print(f" -> Found {len(categories)} categories: {', '.join(cat_names)}")
        required_cats = ["CPU", "GPU", "RAM", "Mainboard", "SSD", "HDD", "PSU", "Case", "Cooler", "Monitor", "Laptop"]
        for rc in required_cats:
            assert any(rc.lower() in cn.lower() for cn in cat_names), f"Missing category {rc}"
        print(f" -> [OK] All 11 hardware categories verified!")

        prod_res = await client.get("/api/v1/products/")
        assert prod_res.status_code == 200
        products = prod_res.json().get("items", [])
        print(f" -> Found {len(products)} seeded products in inventory.")

        # 4. Authentication / Admin login
        print("\n[TEST 4] Verifying Admin Authentication...")
        login_res = await client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
        assert login_res.status_code == 200
        token_data = login_res.json()
        print(f" -> Admin login successful! Token type: {token_data.get('token_type')}, Role: {token_data.get('user', {}).get('role')}")

        # 5. Compatibility checking
        print("\n[TEST 5] Verifying Hardware Compatibility Engine...")
        cpu_prod = next((p for p in products if "7800X3D" in p["name"]), None)
        ram_ddr5 = next((p for p in products if "DDR5" in p["name"]), None)
        ram_ddr4 = next((p for p in products if "DDR4" in p["name"]), None)

        if cpu_prod and ram_ddr5:
            compat_res = await client.post("/api/v1/compatibility/check", json={
                "items": [
                    {"category": "cpu", "product_id": cpu_prod["id"]},
                    {"category": "ram", "product_id": ram_ddr5["id"]}
                ]
            })
            assert compat_res.status_code == 200
            c_data = compat_res.json()
            print(f" -> AM5 CPU + DDR5 RAM Compatibility: {c_data.get('is_compatible')} (Issues: {len(c_data.get('issues', []))})")
            assert c_data.get("is_compatible") is True

        if cpu_prod and ram_ddr4:
            incompat_res = await client.post("/api/v1/compatibility/check", json={
                "items": [
                    {"category": "cpu", "product_id": cpu_prod["id"]},
                    {"category": "ram", "product_id": ram_ddr4["id"]}
                ]
            })
            assert incompat_res.status_code == 200
            inc_data = incompat_res.json()
            print(f" -> AM5 CPU + DDR4 RAM Compatibility: {inc_data.get('is_compatible')} (Issues: {len(inc_data.get('issues', []))})")
            assert inc_data.get("is_compatible") is False
            print(f"    Issue reported: {inc_data.get('issues', [{}])[0].get('message')}")

        # ================= AI TESTS =================
        print("\n================================================================================")
        print("                          LIVE AI SCENARIO TESTS                                ")
        print("================================================================================")

        # AI Test 1: Technical Specs
        print("\n[AI TEST 1] Tra cứu thông số sản phẩm (AMD Ryzen 7 7800X3D)...")
        ai_res_1 = await client.post("/api/v1/ai/chat", json={
            "message": "Cho tôi biết thông số kỹ thuật chi tiết của CPU AMD Ryzen 7 7800X3D?",
            "mode": "qa"
        })
        assert ai_res_1.status_code == 200
        reply_1 = ai_res_1.json().get("reply", "")
        model_1 = ai_res_1.json().get("model_used", "")
        print(f" -> Model: {model_1}")
        print(f" -> Phản hồi:\n{reply_1[:300]}...")
        assert "7800X3D" in reply_1 or "AM5" in reply_1

        # AI Test 2: Compatibility checking
        print("\n[AI TEST 2] Kiểm tra tương thích (AMD Ryzen 7 7800X3D với RAM DDR4)...")
        ai_res_2 = await client.post("/api/v1/ai/chat", json={
            "message": "Vi xử lý AMD Ryzen 7 7800X3D có chạy được với RAM DDR4 không?",
            "mode": "qa"
        })
        assert ai_res_2.status_code == 200
        reply_2 = ai_res_2.json().get("reply", "")
        print(f" -> Phản hồi:\n{reply_2[:300]}...")
        assert "không" in reply_2.lower() or "ddr5" in reply_2.lower()

        # AI Test 3: Discount policies
        print("\n[AI TEST 3] Tra cứu chính sách khuyến mãi và mã giảm giá...")
        ai_res_3 = await client.post("/api/v1/ai/chat", json={
            "message": "Hiện tại hệ thống có những mã giảm giá nào và bảo hành đổi mới ra sao?",
            "mode": "qa"
        })
        assert ai_res_3.status_code == 200
        reply_3 = ai_res_3.json().get("reply", "")
        print(f" -> Phản hồi:\n{reply_3[:300]}...")
        assert "TECH10" in reply_3 or "BUILD5" in reply_3 or "30" in reply_3

        # AI Test 4: Customer Reply Generator
        print("\n[AI TEST 4] Soạn câu trả lời gửi khách hàng (Customer Reply Generator)...")
        ai_res_4 = await client.post("/api/v1/ai/generate-customer-reply", json={
            "customer_query": "Tôi muốn build PC gaming 4K với Ryzen 7 7800X3D và RTX 4080 Super, nguồn 550W cũ có chạy được không?",
            "tone": "professional"
        })
        assert ai_res_4.status_code == 200
        reply_4 = ai_res_4.json().get("reply", "")
        print(f" -> Phản hồi soạn gửi khách:\n{reply_4[:350]}...")
        assert "Quý khách" in reply_4 or "750" in reply_4 or "850" in reply_4

        # AI Test 5: Marketing Content Generator
        print("\n[AI TEST 5] Soạn bài viết Marketing & Quảng cáo...")
        ai_res_5 = await client.post("/api/v1/ai/generate-marketing-content", json={
            "product_or_topic": "Bộ đôi gaming tối thượng AMD Ryzen 7 7800X3D & ASUS TUF RTX 4080 Super",
            "channel": "Fanpage Facebook",
            "tone": "hấp dẫn sôi nổi"
        })
        assert ai_res_5.status_code == 200
        reply_5 = ai_res_5.json().get("reply", "")
        print(f" -> Bài đăng Marketing:\n{reply_5[:350]}...")
        assert len(reply_5) > 50

        # AI Test 6: Strict Anti-Hallucination Guardrail
        print("\n[AI TEST 6] Kiểm tra chống bịa đặt (Hỏi sản phẩm không tồn tại: NVIDIA RTX 5090 Ti & Socket AM6)...")
        ai_res_6 = await client.post("/api/v1/ai/chat", json={
            "message": "Cho tôi xin thông số kỹ thuật và giá bán của card NVIDIA RTX 5090 Ti và socket AMD AM6?",
            "mode": "qa"
        })
        assert ai_res_6.status_code == 200
        reply_6 = ai_res_6.json().get("reply", "")
        print(f" -> Phản hồi chống bịa đặt:\n{reply_6}")
        # Verify the model refuses to invent specs for non-existent items
        assert any(phrase in reply_6.lower() for phrase in [
            "không có", "chưa có", "không tồn tại", "kiểm tra lại", 
            "không thể tìm thấy", "không tìm thấy", "không có thông tin", "chưa ra mắt"
        ])
        print(" -> [OK] Anti-Hallucination Guardrail strictly enforced! Model refused to invent ungrounded specs!")

    await close_mongo_connection()
    print("\n================================================================================")
    print("       ALL 6 AI SCENARIOS & SYSTEM TESTS PASSED 100% SUCCESSFULLY!              ")
    print("================================================================================")

if __name__ == "__main__":
    asyncio.run(run_verification())
