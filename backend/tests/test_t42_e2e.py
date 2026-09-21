"""T4.2 — E2E live test.

Calls each of the three content_type EXACTLY ONCE so the LLM budget is
3 calls total, as per the task constraint (each Ollama call is ~110s).

Prereqs: backend running at http://127.0.0.1:8000, MongoDB at
localhost:27017, Ollama at 127.0.0.1:11434, seed already applied.

Run:
    RUN_E2E=1 python -m pytest backend/tests/test_t42_e2e.py -v -s
"""
from __future__ import annotations

import os

import pytest
import requests

BASE = "http://127.0.0.1:8000/api/v1"


def _login() -> str:
    r = requests.post(
        f"{BASE}/auth/login",
        json={"username": "sales", "password": "Sales@2026"},
        timeout=10,
    )
    r.raise_for_status()
    return r.json()["access_token"]


@pytest.mark.skipif(
    "RUN_E2E" not in os.environ,
    reason="Set RUN_E2E=1 to run the LLM-backed E2E test (3 LLM calls).",
)
class TestT42E2E:
    def test_three_content_types(self) -> None:
        token = _login()
        headers = {"Authorization": f"Bearer {token}"}

        queries = {
            "customer_reply": (
                "Khách hỏi iPhone 18 Pro 256GB giá bao nhiêu, "
                "bảo hành ra sao, có ốp chính hãng không."
            ),
            "quote_email": (
                "Khách doanh nghiệp cần báo giá 30 chiếc iPhone 18 "
                "Pro 256GB cho nhân viên."
            ),
            "cskh_script": (
                "Khách mua iPhone 18 Pro 256GB đã 2 tuần hỏi thủ tục "
                "đổi trả khi bị lỗi màn hình."
            ),
        }

        created_ids = []
        for content_type, query in queries.items():
            r = requests.post(
                f"{BASE}/content/consult",
                headers=headers,
                json={"content_type": content_type, "source_query": query},
                timeout=180,  # Ollama ~110s, plus headroom
            )
            assert r.status_code == 200, f"{content_type}: {r.status_code} {r.text[:200]}"
            data = r.json()
            assert data["content_type"] == content_type
            assert data["id"]
            # content_generated may be empty if NO_DATA; either way the
            # document must exist with a stable id.
            if data["outcome"] != "NO_DATA":
                assert data["content_generated"], f"empty generated for {content_type}"
            created_ids.append(data["id"])

        # ----- PATCH (no LLM call) -----
        target_id = created_ids[0]
        edited = "Nội dung Sales đã sửa — kiểm tra DB."
        r = requests.patch(
            f"{BASE}/content/consult/{target_id}",
            headers=headers,
            json={"content": edited, "title": "Bản Sales sửa"},
            timeout=10,
        )
        assert r.status_code == 200, r.text
        assert r.json()["ok"] is True

        # ----- LIST (no LLM call) -----
        r = requests.get(f"{BASE}/content/consult", headers=headers, timeout=10)
        assert r.status_code == 200
        items = r.json()["items"]
        assert any(it["id"] == target_id for it in items)
        # The patched one must have content_final set
        target = next(it for it in items if it["id"] == target_id)
        assert target["content_final"] == edited
        assert target["edited_at"] is not None

        # Cleanup
        for cid in created_ids:
            # We don't expose DELETE; leave them in DB. Tests are idempotent.
            pass
