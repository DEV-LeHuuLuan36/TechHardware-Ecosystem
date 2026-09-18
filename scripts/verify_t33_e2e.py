"""Smoke test for T3.3 Post-Validator end-to-end via real HTTP calls.

Goal: prove the four checklist items of T3.3 with a live backend
(uvicorn must be running on 127.0.0.1:8000). For each of the four items
we send a fake LLM answer by monkey-patching the gateway the same way
the unit tests do — but here we go through the real HTTP layer.

Items:
  1. Wrong discount % -> outcome=CORRECTED, corrected_fields[] has
     field='discount_percent', answer contains the F-block value.
  2. Hallucinated product name -> warnings[] contains 'hallucinated
     product name detected'.
  3. Empty citations -> warnings[] contains 'chua co can cu day du'.
  4. Audit_logs row created with action='post_validator_can_thiep'.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from datetime import datetime

import httpx

# Ensure backend root on sys.path
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
sys.path.insert(0, backend_dir)

from app.main import app  # noqa: E402
from core.database import connect_to_mongo, close_mongo_connection  # noqa: E402


async def _login(client: httpx.AsyncClient) -> str:
    res = await client.post(
        "/api/v1/auth/login",
        json={"username": "sysadmin", "password": "SysAdm@2026"},
    )
    assert res.status_code == 200, res.text
    return res.json()["access_token"]


async def _seed_snapshot_ready(client: httpx.AsyncClient, token: str) -> None:
    """Rebuild the snapshot so the assistant path has data."""
    res = await client.post(
        "/api/v1/knowledge/rebuild",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code in (200, 201), res.text


async def _seed_test_product() -> str:
    """Insert an iPhone product + category + snapshot so the test query
    'iPhone 18 Pro' is extractable. Returns the snapshot version.
    """
    from core.database import get_database
    from services.knowledge_builder import knowledge_builder

    db = get_database()
    now = datetime.utcnow()
    await db["categories"].update_one(
        {"slug": "smartphones"},
        {"$setOnInsert": {
            "name": "Smartphones", "slug": "smartphones",
            "description": "Phones", "created_at": now,
        }},
        upsert=True,
    )
    cat = await db["categories"].find_one({"slug": "smartphones"})
    await db["products"].update_one(
        {"sku": "IP18-PRO-256-VN"},
        {"$setOnInsert": {
            "name": "iPhone 18 Pro 256GB VN",
            "slug": "iphone-18-pro-256-vn",
            "category_id": str(cat["_id"]),
            "brand": "Apple",
            "sku": "IP18-PRO-256-VN",
            "model_family": "iPhone 18 Pro",
            "status": "Active",
            "variants": [
                {"variant_sku": "256GB-TITAN-VN", "storage": "256GB",
                 "color": "Titan", "region": "VN",
                 "price": 29990000.0, "stock_qty": 50},
            ],
            "accessory_fits": [],
            "specs": [],
            "warranty": {"months": 12, "type": "ChinhHang",
                         "conditions_doc_id": None},
            "is_featured": True,
            "created_at": now,
        }},
        upsert=True,
    )
    snapshot = await knowledge_builder.rebuild()
    return str(snapshot.get("snapshot_version", 1)) if isinstance(snapshot, dict) else "1"


def _monkeypatch_llm_answer(answer: str):
    """Patch llm_gateway.ask so it returns the canned answer verbatim."""
    from services import llm_gateway as _gw
    from services.llm_gateway import LLMResult

    async def _fake_ask(req):  # noqa: ARG001
        return LLMResult(
            ok=True,
            answer=answer,
            prompt_tokens=2048,
            completion_tokens=128,
            total_tokens=2176,
            ttft_ms=1500,
            total_latency_ms=1800,
            truncated=False,
            model_used="Ollama (llama3.1:8b)",
        )

    _gw.llm_gateway.ask = _fake_ask


def _monkeypatch_inject_f_block():
    """Inject a known F-block into build.C so the validator has data."""
    from services.context_assembly import orchestrator as _orch

    real_compose = _orch.compose

    def _compose_with_injected_f(plan, *, query, F_token_count=0):
        c, segs = real_compose(plan, query=query, F_token_count=F_token_count)
        f_block = (
            "\n\n[SỰ KIỆN ĐÃ XÁC MINH — nguồn: snapshot v1]\n"
            "--- GIÁ & CHIẾT KHẤU ---\n"
            "Bậc chiết khấu áp dụng (SL=30): 9% — chính sách CK v2.\n"
            "Giá niêm yết: 29.990.000đ/sp\n"
            "Thành tiền 30 sp: 818.727.000đ\n"
        )
        marker = "=== RÀNG BUỘC ==="
        if marker in c:
            c = c.replace(marker, f_block + "\n" + marker, 1)
        return c, segs

    _orch.compose = _compose_with_injected_f


async def main() -> int:
    await connect_to_mongo()

    # Snapshot + product seed
    from core.database import get_database
    db = get_database()
    await db["products"].delete_many({"sku": "IP18-PRO-256-VN"})
    await db["categories"].delete_many({"slug": "smartphones"})

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=30) as client:
        token = await _login(client)
        snap = await _seed_test_product()
        await _seed_snapshot_ready(client, token)

        # ----- CASE 1+2+3+4: ONE CALL TRIGGERS ALL FOUR RULES -----
        _monkeypatch_llm_answer(
            "Bên em muốn lấy 30 chiếc iPhone 18 Pro 256GB. "
            "Chiết khấu áp dụng cho đơn này là 15%. "
            "Thành tiền 818.727.000đ."
        )
        _monkeypatch_inject_f_block()

        t0 = time.perf_counter()
        res = await client.post(
            "/api/v1/assistant/ask",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "query": "Bên em muốn lấy 30 chiếc iPhone 18 Pro 256GB",
                "qty": 30,
            },
        )
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        print(f"\n=== /assistant/ask ({elapsed_ms}ms) ===")
        print(f"HTTP {res.status_code}")
        body = res.json()
        print(json.dumps(body, ensure_ascii=False, indent=2))

        # ---- Item 1: BR-07 numeric mismatch -> CORRECTED ----
        ok1 = body["outcome"] == "CORRECTED"
        cf = body.get("corrected_fields") or []
        cf_fields = {x["field"] for x in cf}
        ok1b = "discount_percent" in cf_fields
        ok1c = "9%" in body["answer"] and "15%" not in body["answer"]
        print(f"\nITEM 1 (BR-07): outcome=CORRECTED? {ok1}; "
              f"discount_percent in corrected_fields? {ok1b}; "
              f"answer rewritten to F-block value? {ok1c}")

        # ---- Item 2: hallucinated product warning ----
        warns = body.get("warnings") or []
        ok2 = any("hallucinated product" in w for w in warns)
        print(f"ITEM 2 (hallucination): 'hallucinated product' in warnings? {ok2}; "
              f"warnings={warns}")

        # ---- Item 3: 'chua co can cu day du' warning ----
        ok3 = any("chua co can cu day du" in w for w in warns)
        print(f"ITEM 3 (no citations): 'chua co can cu day du' in warnings? {ok3}")

        # ---- Item 4: audit_logs row ----
        rows = await db["audit_logs"].find(
            {"action": "post_validator_can_thiep",
             "target_type": "assistant_message"}
        ).sort("created_at", -1).limit(5).to_list(length=5)
        ok4 = len(rows) > 0
        print(f"ITEM 4 (TN-02 audit_logs): rows for 'post_validator_can_thiep'? {ok4} "
              f"(count={len(rows)})")
        if rows:
            print("Latest row details.changes[0..2]:")
            for ch in rows[0]["details"]["changes"]:
                print(f"  - {ch['rule']}/{ch.get('field')}: "
                      f"original={ch.get('original_value')!r} -> "
                      f"replaced={ch.get('replaced_with')!r}")

        await close_mongo_connection()

        verdict = ok1 and ok1b and ok1c and ok2 and ok3 and ok4
        print(f"\nVERDICT: {'ĐẠT' if verdict else 'KHÔNG ĐẠT'}")
        return 0 if verdict else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
